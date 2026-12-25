"""TC-177: the Helm chart renders a deployable serving pod, Service, PVC and ingestion Jobs.

Every check renders the chart with the real helm binary and parses the output with PyYAML. A
missing helm binary FAILS these tests; it never skips them.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.conformance import pilot_pins
from tests.infra.test_helm_pilots_match_compose import _command_segments, _find_segment

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART = REPO_ROOT / "infra" / "helm" / "foss-mcp"
COMPOSE = REPO_ROOT / "docker-compose.yml"
TAG = "tc177-test-tag"
SERVING_IMAGE = f"foss-mcp-serving:{TAG}"
INGESTION_IMAGE = f"foss-mcp-ingestion:{TAG}"

# The four pilots whose ingestion arguments are checked against docker-compose.yml. Each entry is
# copied from that file's ingest-<family>-<platform> service, except the two values a data card moves (maxTypes and
# the library commit), which are the pilot's own pin (TC-903: ``max_types`` and ``library_commit``).
PILOTS: list[dict[str, Any]] = [
    {
        "family": "pdf",
        "platform": "net",
        "sourceKind": "self_extracted",
        "heldBy": "ingestion-pdf-net",
        "apiSurface": "/app/fixtures/pdf_net/api_surface.json",
        "title": "pdf/net API surface",
        # re-extracted by TC-530: 300 -> 901; TC-558: 901 -> 915 (14 delegate types)
        "maxTypes": pilot_pins.pin("pdf_net")["max_types"],
        "furnishedPage": "/app/fixtures/furnished/pdf_net/pages/_index.md",
        "manifestPath": "src/Aspose.Pdf.Foss.csproj",
        "library": {
            "repository": "aspose-pdf-foss/Aspose.PDF-FOSS-for-.NET",
            "commit": pilot_pins.pin("pdf_net")["library_commit"],
            "platform": "dotnet",
            "csproj": "src/Aspose.Pdf.Foss.csproj",
        },
    },
    {
        "family": "pdf",
        "platform": "typescript",
        "sourceKind": "self_extracted",
        "heldBy": "ingestion-pdf-typescript",
        "apiSurface": "/app/fixtures/pdf_typescript/api_surface.json",
        "title": "pdf/typescript API surface",
        # TC-550: 300 -> 4393; TC-533: 4393 -> 541 (export surface only); TC-893: 541 -> 536 (TC-883)
        "maxTypes": pilot_pins.pin("pdf_typescript")["max_types"],
        "furnishedPage": "/app/fixtures/furnished/pdf_typescript/pages/_index.md",
        "manifestPath": "package.json",
        "library": {
            "repository": "aspose-pdf-foss/Aspose.PDF-FOSS-for-TypeScript",
            "commit": pilot_pins.pin("pdf_typescript")["library_commit"],
            "platform": "typescript",
            "packageName": "@asposefoss/pdf",
        },
    },
    {
        "family": "pdf",
        "platform": "cpp",
        "sourceKind": "self_extracted",
        "heldBy": "ingestion-pdf-cpp",
        "apiSurface": "/app/fixtures/pdf_cpp/api_surface.json",
        "title": "pdf/cpp API surface",
        # re-extracted by TC-550: 300 -> 359; TC-534: 359 -> 300 (the fixture now holds 282 entries)
        "maxTypes": pilot_pins.pin("pdf_cpp")["max_types"],
        # TC-375: values.yaml's pdf/cpp pilot now has a furnishedPage and docker-compose.yml's
        # ingest-pdf-cpp passes --furnished-page with the library flags, so this synthetic pilot
        # carries the same page and library block, copied verbatim from values.yaml's own
        # pdf/cpp pilot. (Before TC-375, TC-327 attempt 2 gave it a library block without a
        # page, because fetch_product_reference.py and fetch_recent_releases.py read
        # $lib.repository/$lib.commit unconditionally.)
        "furnishedPage": "/app/fixtures/furnished/pdf_cpp/pages/_index.md",
        "manifestPath": "CMakeLists.txt",
        "library": {
            "repository": "aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp",
            "commit": pilot_pins.pin("pdf_cpp")["library_commit"],
            "platform": "cpp",
        },
    },
    {
        "family": "cells",
        "platform": "rust",
        "sourceKind": "self_extracted",
        "heldBy": "ingestion-cells-rust",
        "apiSurface": "/app/fixtures/cells_rust/api_surface.json",
        "title": "cells/rust API surface",
        "maxTypes": pilot_pins.pin("cells_rust")["max_types"],
        "furnishedPage": "/app/fixtures/furnished/cells_rust/pages/_index.md",
        "manifestPath": "Cargo.toml",
        "library": {
            "repository": "aspose-cells-foss/Aspose.Cells-FOSS-for-Rust",
            "commit": pilot_pins.pin("cells_rust")["library_commit"],
            "platform": "rust",
            "crateName": "aspose-cells-foss-rust",
        },
    },
]


def _helm() -> str:
    helm = shutil.which("helm")
    if helm is None:
        pytest.fail(
            "helm is not on PATH. TC-177 requires it: source scripts/toolchain/activate.ps1, "
            "which adds C:\\dev-tools\\foss-mcp\\helm\\windows-amd64."
        )
    return helm


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_helm(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )


def _render(*extra: str, tag: str | None = TAG) -> list[dict[str, Any]]:
    args = ["template", "foss-mcp", str(CHART)]
    if tag is not None:
        args += ["--set", f"image.tag={tag}"]
    args += list(extra)
    result = _run(args)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _by_kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in docs if doc.get("kind") == kind]


def _pod_specs(docs: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """(workload, pod spec, container) for every Deployment and Job container."""
    found = []
    for doc in docs:
        if doc.get("kind") in ("Deployment", "Job"):
            spec = doc["spec"]["template"]["spec"]
            for container in spec["containers"]:
                found.append((doc, spec, container))
    return found


def _serving(docs: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    deployments = _by_kind(docs, "Deployment")
    assert len(deployments) == 1, f"expected one serving Deployment, got {len(deployments)}"
    spec = deployments[0]["spec"]["template"]["spec"]
    return deployments[0], spec, spec["containers"][0]


def _pilot_values(tmp_path: Path) -> Path:
    values = tmp_path / "pilots.yaml"
    values.write_text(yaml.safe_dump({"ingestion": {"pilots": PILOTS}}), encoding="utf-8")
    return values


def _job_name(pilot: dict[str, Any]) -> str:
    return f"foss-mcp-pdf-net-ingest-{pilot['family']}-{pilot['platform']}"


def test_helm_binary_resolves_and_runs() -> None:
    result = _run(["version", "--short"])
    assert result.returncode == 0, result.stderr
    assert "v3." in result.stdout, result.stdout


def test_chart_lints_clean_with_a_required_tag() -> None:
    result = _run(["lint", str(CHART), "--set", f"image.tag={TAG}"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 chart(s) failed" in result.stdout, result.stdout


def test_render_refuses_to_run_without_an_image_tag() -> None:
    result = _run(["template", "foss-mcp", str(CHART)])
    assert result.returncode != 0, "rendering with no image.tag must fail"
    assert "image.tag must be set to a pinned version or digest" in result.stderr, result.stderr


def test_serving_deployment_runs_the_http_entrypoint() -> None:
    _, _, container = _serving(_render())
    assert container["command"] == ["python", "/app/infra/serve_http.py"]


def test_serving_pod_has_liveness_and_readiness_probes_on_8080() -> None:
    _, _, container = _serving(_render())
    liveness = container["livenessProbe"]["httpGet"]
    readiness = container["readinessProbe"]["httpGet"]
    assert liveness["path"] == "/healthz"
    assert liveness["port"] == 8080
    assert readiness["path"] == "/readyz"
    assert readiness["port"] == 8080
    assert container["readinessProbe"]["initialDelaySeconds"] > 0
    assert container["readinessProbe"]["periodSeconds"] > 0


def test_every_pod_runs_non_root_with_a_read_only_root_and_a_tmp_mount() -> None:
    pods = _pod_specs(_render())
    assert len(pods) >= 2, "expected the serving Deployment and at least one ingestion Job"
    for workload, spec, container in pods:
        name = workload["metadata"]["name"]
        assert spec["securityContext"]["runAsNonRoot"] is True, name
        assert spec["securityContext"]["runAsUser"] == 10001, name
        sc = container["securityContext"]
        assert sc["allowPrivilegeEscalation"] is False, name
        assert sc["readOnlyRootFilesystem"] is True, name
        assert sc["capabilities"]["drop"] == ["ALL"], name
        mount_paths = {mount["mountPath"] for mount in container["volumeMounts"]}
        assert "/tmp" in mount_paths, name


def test_no_image_is_latest_and_the_release_tag_is_applied() -> None:
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    assert values["image"]["tag"] != "latest"
    images = {container["image"] for _, _, container in _pod_specs(_render())}
    assert images == {SERVING_IMAGE, INGESTION_IMAGE}, images
    assert not any(image.endswith(":latest") for image in images)


def test_service_routes_port_80_to_the_http_port_for_serving_only() -> None:
    services = _by_kind(_render(), "Service")
    assert len(services) == 1, "expected exactly one Service"
    spec = services[0]["spec"]
    assert spec["type"] == "ClusterIP"
    assert spec["ports"][0]["port"] == 80
    assert spec["ports"][0]["targetPort"] == 8080
    assert spec["selector"]["app.kubernetes.io/component"] == "serving"


def test_serving_init_container_waits_for_both_the_product_reference_and_recent_releases_sidecars() -> None:
    # G2/TC-251: the ingestion Job's own chain runs fetch_product_reference.py strictly before
    # fetch_recent_releases.py, so the initContainer must gate on BOTH sidecar files - gating on
    # the first alone lets the serving container start before the second file exists, and
    # serve_http.py reads it exactly once at boot with no refresh. The default values.yaml
    # deployment identity is pdf/net.
    _, spec, _ = _serving(_render())
    init_containers = spec["initContainers"]
    assert len(init_containers) == 1, "expected exactly one initContainer"
    command = " ".join(init_containers[0]["command"])
    assert "product_reference_pdf_net.json" in command
    assert "recent_releases_pdf_net.json" in command


def test_manifests_claim_exists_and_serving_mounts_it_read_only_at_data_manifests() -> None:
    docs = _render()
    claims = _by_kind(docs, "PersistentVolumeClaim")
    assert len(claims) == 1, "expected exactly one PersistentVolumeClaim"
    claim_name = claims[0]["metadata"]["name"]
    _, spec, container = _serving(docs)
    volumes = {volume["name"]: volume for volume in spec["volumes"]}
    assert volumes["manifests"]["persistentVolumeClaim"]["claimName"] == claim_name
    mounts = {mount["mountPath"]: mount for mount in container["volumeMounts"]}
    assert mounts["/data/manifests"]["readOnly"] is True


def test_one_ingestion_job_is_rendered_per_listed_pilot_all_on_the_same_claim(tmp_path: Path) -> None:
    docs = _render("-f", str(_pilot_values(tmp_path)))
    jobs = _by_kind(docs, "Job")
    names = sorted(job["metadata"]["name"] for job in jobs)
    assert names == sorted(_job_name(pilot) for pilot in PILOTS)
    claim_name = _by_kind(docs, "PersistentVolumeClaim")[0]["metadata"]["name"]
    for job in jobs:
        spec = job["spec"]
        assert spec["backoffLimit"] == 2
        pod = spec["template"]["spec"]
        assert pod["restartPolicy"] == "Never"
        volumes = {volume["name"]: volume for volume in pod["volumes"]}
        assert volumes["manifests"]["persistentVolumeClaim"]["claimName"] == claim_name
        mounts = {mount["mountPath"]: mount for mount in pod["containers"][0]["volumeMounts"]}
        assert mounts["/data/manifests"].get("readOnly") is not True


def test_default_values_render_exactly_one_ingestion_job_for_the_deployment_identity() -> None:
    # TC-195 amendment: the chart runs one ingestion Job per entry of ingestion.pilots, and the
    # POC lists thirty-two pilots (TC-226 grew it from fourteen to twenty; TC-231 grew it from twenty
    # to twenty-eight; TC-235 grew it from twenty-eight to thirty-five; TC-236 grew it from
    # thirty-five to forty; TC-551 removed eight pilots). The original assertion, exactly one Job, predates the POC. The
    # expected names are written out here, not derived from values.yaml, so the set is pinned.
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    jobs = _by_kind(_render(), "Job")
    names = sorted(job["metadata"]["name"] for job in jobs)
    # re-pinned by TC-551: 40 -> 32
    assert len(jobs) == len(pilots) == 32
    assert names == sorted(
        [
            "foss-mcp-pdf-net-ingest-pdf-net",
            "foss-mcp-pdf-net-ingest-slides-python",
            "foss-mcp-pdf-net-ingest-pdf-typescript",
            "foss-mcp-pdf-net-ingest-pdf-go",
            "foss-mcp-pdf-net-ingest-pdf-java",
            "foss-mcp-pdf-net-ingest-cells-rust",
            "foss-mcp-pdf-net-ingest-pdf-cpp",
            "foss-mcp-pdf-net-ingest-words-python",
            "foss-mcp-pdf-net-ingest-words-net",
            "foss-mcp-pdf-net-ingest-slides-java",
            "foss-mcp-pdf-net-ingest-cells-go",
            "foss-mcp-pdf-net-ingest-cells-typescript",
            "foss-mcp-pdf-net-ingest-cells-cpp",
            "foss-mcp-pdf-net-ingest-cells-net",
            "foss-mcp-pdf-net-ingest-cells-python",
            "foss-mcp-pdf-net-ingest-pdf-python",
            "foss-mcp-pdf-net-ingest-slides-cpp",
            "foss-mcp-pdf-net-ingest-slides-net",
            "foss-mcp-pdf-net-ingest-email-python",
            "foss-mcp-pdf-net-ingest-email-cpp",
            "foss-mcp-pdf-net-ingest-email-net",
            "foss-mcp-pdf-net-ingest-barcode-python",
            "foss-mcp-pdf-net-ingest-note-python",
            "foss-mcp-pdf-net-ingest-html-python",
            "foss-mcp-pdf-net-ingest-page-python",
            "foss-mcp-pdf-net-ingest-imaging-net",
            "foss-mcp-pdf-net-ingest-cells-java",
            "foss-mcp-pdf-net-ingest-3d-python",
            "foss-mcp-pdf-net-ingest-3d-typescript",
            "foss-mcp-pdf-net-ingest-3d-net",
            "foss-mcp-pdf-net-ingest-3d-java",
            "foss-mcp-pdf-net-ingest-tex-python",
        ]
    )
    assert "foss-mcp-pdf-net-ingest-pdf-net" in names


def _split_on_double_ampersand(tokens: list[str]) -> list[list[str]]:
    """Split a shell token stream on bare `&&` into the chain's separate steps - the identical
    algorithm scripts/release/regenerate_local.py's _split_chain uses to pull the same two-step
    chain apart for the local script (G3/TC-908). docker-compose.yml's ingest-<pilot> service
    still runs build_chunks.py && ingest.py && <sidecar steps> as one combined chain in a single
    container; the Helm Job splits only the first two steps into their own initContainers, never
    sharing a container or an environment (see infra/helm/foss-mcp/templates/ingestion-job.yaml).
    """
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token == "&&":
            segments.append([])
        else:
            segments[-1].append(token)
    return segments


def test_each_ingestion_job_runs_the_same_two_step_chain_as_docker_compose(tmp_path: Path) -> None:
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    jobs = {
        job["metadata"]["name"]: job for job in _by_kind(_render("-f", str(_pilot_values(tmp_path))), "Job")
    }
    for pilot in PILOTS:
        service = compose[f"ingest-{pilot['family']}-{pilot['platform']}"]
        job = jobs[_job_name(pilot)]
        init_containers = job["spec"]["template"]["spec"]["initContainers"]
        assert len(init_containers) == 2, pilot
        build_container, ingest_container = init_containers
        assert build_container["name"] == "build-chunks", pilot
        assert ingest_container["name"] == "ingest", pilot
        segments = _split_on_double_ampersand(shlex.split(service["command"][0]))
        build_segment, ingest_segment = segments[0], segments[1]
        assert build_container["command"] == service["entrypoint"], pilot
        assert ingest_container["command"] == service["entrypoint"], pilot
        assert shlex.split(build_container["args"][0]) == build_segment, pilot
        assert shlex.split(ingest_container["args"][0]) == ingest_segment, pilot


def _sidecars_container(job: dict[str, Any]) -> dict[str, Any]:
    containers = job["spec"]["template"]["spec"]["containers"]
    matches = [container for container in containers if container["name"] == "sidecars"]
    assert len(matches) == 1, job["metadata"]["name"]
    return matches[0]


def _fallback_clause(segment: list[str]) -> list[str]:
    """Everything from the `||` token (inclusive) to the end of an `&&`-separated, brace-grouped
    segment - the fallback clause G3/TC-575/TC-580 made visible for fetch_product_reference.py."""
    index = segment.index("||")
    return segment[index:]


def test_sidecars_fetch_product_reference_fallback_matches_docker_compose_for_every_manifest_path_pilot() -> (
    None
):
    # G3/TC-926: test_each_ingestion_job_runs_the_same_two_step_chain_as_docker_compose (above)
    # intentionally stops at segments[0]/[1] (build_chunks.py, ingest.py) of each Job's two
    # initContainers - its own docstring says so. The fetch_product_reference.py fallback-visibility
    # construct G3/TC-575 wired into the Helm template, and G3/TC-580 mirrored into docker-compose.yml,
    # lives in segments[2:] - inside the Job's separate "sidecars" container
    # (infra/helm/foss-mcp/templates/ingestion-job.yaml line ~265), which no prior committed test
    # ever compared against docker-compose.yml, for any pilot. This closes that gap for every
    # manifestPath pilot in one sweep, so TC-580's own already-committed negative control (reverting
    # docker-compose.yml's pdf/net fallback back to a bare '|| true; }') becomes meaningfully real
    # again: this test must fail under that exact mutation.
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    manifest_pilots = [pilot for pilot in pilots if pilot.get("manifestPath")]
    assert manifest_pilots, "expected at least one manifestPath pilot in values.yaml"
    jobs = {job["metadata"]["name"]: job for job in _by_kind(_render(), "Job")}
    for pilot in manifest_pilots:
        family, platform = pilot["family"], pilot["platform"]
        job_name = f"foss-mcp-pdf-net-ingest-{family}-{platform}"
        assert job_name in jobs, job_name
        sidecars = _sidecars_container(jobs[job_name])
        rendered_segments = _split_on_double_ampersand(shlex.split(sidecars["args"][0]))
        compose_segments = _command_segments(family, platform)
        # The sidecars container runs only the manifestPath-conditional chain (fetch_product_reference.py,
        # verify_product_reference_install.py, fetch_recent_releases.py) - build_chunks.py and
        # ingest.py run earlier, in their own separate initContainers, never in this container.
        # docker-compose.yml runs all five steps in one combined chain in a single service command.
        assert len(rendered_segments) == 3, (family, platform, rendered_segments)
        assert len(compose_segments) == 5, (family, platform, compose_segments)
        rendered_fetch_segment = next(
            (segment for segment in rendered_segments if "/app/infra/fetch_product_reference.py" in segment),
            None,
        )
        assert rendered_fetch_segment is not None, job_name
        compose_fetch_segment = _find_segment(family, platform, "fetch_product_reference.py")
        assert compose_fetch_segment is not None, (family, platform)
        assert _fallback_clause(rendered_fetch_segment) == _fallback_clause(compose_fetch_segment), (
            family,
            platform,
        )


def test_sidecars_fetch_product_reference_fallback_is_visible_in_the_rendered_chart() -> None:
    """A compose-independent check that G3/TC-575's visible-warning fix is actually present in the
    Helm-rendered chart itself, for every manifestPath pilot. The parity test above only proves the
    chart and docker-compose.yml agree with each other - it would not catch a regression that
    reverted BOTH sides back to a bare '|| true; }' at once, since the two would still be
    byte-identical to each other. This test guards that blind spot directly against the chart's own
    rendered output."""
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    manifest_pilots = [pilot for pilot in pilots if pilot.get("manifestPath")]
    assert manifest_pilots, "expected at least one manifestPath pilot in values.yaml"
    jobs = {job["metadata"]["name"]: job for job in _by_kind(_render(), "Job")}
    for pilot in manifest_pilots:
        family, platform = pilot["family"], pilot["platform"]
        job_name = f"foss-mcp-pdf-net-ingest-{family}-{platform}"
        assert job_name in jobs, job_name
        sidecars = _sidecars_container(jobs[job_name])
        command = sidecars["args"][0]
        assert f"WARNING: fetch_product_reference.py failed for {family}/{platform}" in command, job_name


def test_every_container_declares_resource_requests_and_limits() -> None:
    for workload, _, container in _pod_specs(_render()):
        resources = container["resources"]
        for key in ("requests", "limits"):
            assert {"cpu", "memory"} <= set(resources[key]), (workload["metadata"]["name"], key)


def _covers_port_53(entry: dict[str, Any]) -> bool:
    port = entry.get("port")
    if port is None:
        return True
    return port <= 53 <= entry.get("endPort", port)


def _rule_permits_port_53(rule: dict[str, Any]) -> bool:
    if "ports" not in rule:
        return True  # no ports list means every port, including 53
    return any(_covers_port_53(entry) for entry in rule["ports"])


def _is_world_or_all_pods(peer: dict[str, Any]) -> bool:
    if peer.get("ipBlock", {}).get("cidr") in ("0.0.0.0/0", "::/0"):
        return True
    # An empty namespaceSelector selects every namespace; with no podSelector restriction that is
    # every pod in the cluster. A podSelector alone is scoped to the policy's own namespace.
    return peer.get("namespaceSelector") == {} and peer.get("podSelector", {}) == {}


def _opens_port_53_to_world_or_all_pods(rule: dict[str, Any]) -> bool:
    if not _rule_permits_port_53(rule):
        return False
    peers = rule.get("to")
    if not peers:
        return True  # no destination list means any destination
    return any(_is_world_or_all_pods(peer) for peer in peers)


def test_dns_egress_reaches_only_kube_dns_on_udp_and_tcp_53() -> None:
    docs = _render()
    serving, _, _ = _serving(docs)
    serving_labels = serving["spec"]["template"]["metadata"]["labels"]
    selecting = [policy for policy in _by_kind(docs, "NetworkPolicy") if _selects(policy, serving_labels)]
    assert len(selecting) == 1, f"expected one NetworkPolicy selecting the serving pods, got {len(selecting)}"
    egress = selecting[0]["spec"]["egress"]
    kube_dns_rules = [
        rule
        for rule in egress
        if {"protocol": "UDP", "port": 53} in rule.get("ports", [])
        and {"protocol": "TCP", "port": 53} in rule.get("ports", [])
        and any(
            peer.get("podSelector", {}).get("matchLabels") == {"k8s-app": "kube-dns"}
            and peer.get("namespaceSelector", {}).get("matchLabels")
            == {"kubernetes.io/metadata.name": "kube-system"}
            for peer in rule.get("to", [])
        )
    ]
    assert kube_dns_rules, "expected an egress rule allowing UDP and TCP 53 to kube-dns in kube-system"
    wide = [rule for rule in egress if _opens_port_53_to_world_or_all_pods(rule)]
    assert wide == [], f"port 53 must not open to 0.0.0.0/0 or to all pods: {wide}"


def _selects(policy: dict[str, Any], labels: dict[str, str]) -> bool:
    """True when the policy's podSelector matches pods carrying these labels (matchLabels only)."""
    selector = policy["spec"]["podSelector"]
    assert "matchExpressions" not in selector, "these checks read matchLabels only"
    return all(labels.get(key) == value for key, value in selector.get("matchLabels", {}).items())


def _grants_any_internet(rule: dict[str, Any]) -> bool:
    if "to" not in rule:
        return True  # an egress rule with no destination list allows every destination
    return any(peer.get("ipBlock", {}).get("cidr") in ("0.0.0.0/0", "::/0") for peer in rule["to"])


def _grants_tcp_443_to_any_destination(rule: dict[str, Any]) -> bool:
    return {"protocol": "TCP", "port": 443} in rule.get("ports", []) and rule.get("to") == [
        {"ipBlock": {"cidr": "0.0.0.0/0"}}
    ]


def test_ingestion_job_pod_template_carries_the_ingestion_component_label() -> None:
    jobs = _by_kind(_render(), "Job")
    assert jobs, "expected at least one ingestion Job"
    for job in jobs:
        labels = job["spec"]["template"]["metadata"]["labels"]
        assert labels.get("app.kubernetes.io/component") == "ingestion", job["metadata"]["name"]


def test_tcp_443_to_any_destination_is_granted_only_to_ingestion_pods() -> None:
    docs = _render()
    grants = [
        (policy, rule)
        for policy in _by_kind(docs, "NetworkPolicy")
        for rule in policy["spec"].get("egress", [])
        if _grants_tcp_443_to_any_destination(rule)
    ]
    assert len(grants) == 1, f"expected exactly one TCP 443 to 0.0.0.0/0 rule, got {len(grants)}"
    policy, _ = grants[0]
    selector = policy["spec"]["podSelector"]["matchLabels"]
    assert selector.get("app.kubernetes.io/component") == "ingestion", selector
    jobs = _by_kind(docs, "Job")
    assert jobs, "expected at least one ingestion Job"
    for job in jobs:
        labels = job["spec"]["template"]["metadata"]["labels"]
        assert _selects(policy, labels), f"the TCP 443 policy must select {job['metadata']['name']}"


def test_serving_pods_receive_no_internet_egress_rule() -> None:
    docs = _render()
    serving, _, _ = _serving(docs)
    serving_labels = serving["spec"]["template"]["metadata"]["labels"]
    assert serving_labels.get("app.kubernetes.io/component") == "serving"
    selecting = [policy for policy in _by_kind(docs, "NetworkPolicy") if _selects(policy, serving_labels)]
    assert selecting, "expected at least one NetworkPolicy to select the serving pods"
    for policy in selecting:
        for rule in policy["spec"].get("egress", []):
            assert not _grants_any_internet(rule), (policy["metadata"]["name"], rule)


def test_serving_policy_grants_no_tcp_443() -> None:
    docs = _render()
    serving, _, _ = _serving(docs)
    serving_labels = serving["spec"]["template"]["metadata"]["labels"]
    selecting = [policy for policy in _by_kind(docs, "NetworkPolicy") if _selects(policy, serving_labels)]
    assert selecting, "expected at least one NetworkPolicy to select the serving pods"
    for policy in selecting:
        for rule in policy["spec"].get("egress", []):
            assert {"protocol": "TCP", "port": 443} not in rule.get("ports", []), (
                policy["metadata"]["name"],
                rule,
            )
    kube_dns_rules = [
        rule
        for policy in selecting
        for rule in policy["spec"].get("egress", [])
        if {"protocol": "UDP", "port": 53} in rule.get("ports", [])
        and {"protocol": "TCP", "port": 53} in rule.get("ports", [])
        and any(
            peer.get("podSelector", {}).get("matchLabels") == {"k8s-app": "kube-dns"}
            and peer.get("namespaceSelector", {}).get("matchLabels")
            == {"kubernetes.io/metadata.name": "kube-system"}
            for peer in rule.get("to", [])
        )
    ]
    assert kube_dns_rules, "the policy selecting the serving pods must keep its DNS rule to kube-dns"


# --- demo mode (demo-deployment.yaml, demo-ingress.yaml): additive, opt-in, self-contained ---

DEMO_TAG = "tc-demo-test-tag"
DEMO_IMAGE = f"foss-mcp-serving:{DEMO_TAG}"


def _render_demo(*extra: str) -> list[dict[str, Any]]:
    return _render("--set", "demo.enabled=true", "--set", f"demo.image.tag={DEMO_TAG}", *extra)


def test_demo_mode_is_off_by_default_and_changes_nothing() -> None:
    # Byte-for-byte the same resource set as before demo mode existed: 1 Deployment, 1 Service,
    # 32 Jobs, 1 PVC, 2 NetworkPolicies, 0 Ingress. Proves the new templates are truly additive.
    docs = _render()
    kinds = sorted(doc["kind"] for doc in docs)
    assert kinds.count("Deployment") == 1
    assert kinds.count("Service") == 1
    assert kinds.count("Ingress") == 0
    # re-pinned by TC-551: 40 -> 32
    assert kinds.count("Job") == 32


def test_demo_mode_renders_one_deployment_and_service_per_pilot() -> None:
    docs = _render_demo()
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    demo_deployments = [
        d
        for d in _by_kind(docs, "Deployment")
        if d["spec"]["template"]["metadata"]["labels"].get("app.kubernetes.io/component") == "demo-serving"
    ]
    demo_services = [
        s
        for s in _by_kind(docs, "Service")
        if s["metadata"]["labels"].get("app.kubernetes.io/component") == "demo-serving"
    ]
    assert len(demo_deployments) == len(pilots), "expected one demo Deployment per pilot in values.yaml"
    assert len(demo_services) == len(pilots), "expected one demo Service per pilot in values.yaml"
    # The original single-pilot Deployment/Service are untouched and still present alongside the new ones.
    assert len(_by_kind(docs, "Deployment")) == len(pilots) + 1
    assert len(_by_kind(docs, "Service")) == len(pilots) + 1


def test_demo_pods_need_no_manifests_volume_initcontainer_or_pvc_reference() -> None:
    docs = _render_demo()
    demo_deployments = [
        d
        for d in _by_kind(docs, "Deployment")
        if d["spec"]["template"]["metadata"]["labels"].get("app.kubernetes.io/component") == "demo-serving"
    ]
    assert demo_deployments, "expected at least one demo Deployment"
    for dep in demo_deployments:
        spec = dep["spec"]["template"]["spec"]
        assert "initContainers" not in spec, dep["metadata"]["name"]
        volume_names = {v["name"] for v in spec.get("volumes", [])}
        assert "manifests" not in volume_names, dep["metadata"]["name"]
        container = spec["containers"][0]
        mount_paths = {m["mountPath"] for m in container["volumeMounts"]}
        assert "/data/manifests" not in mount_paths, dep["metadata"]["name"]
        assert "/tmp" in mount_paths, dep["metadata"]["name"]
        assert container["image"] == DEMO_IMAGE, dep["metadata"]["name"]


def test_demo_deployments_each_carry_their_own_real_pilot_identity() -> None:
    docs = _render_demo()
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    demo_deployments = {
        d["metadata"]["name"]: d
        for d in _by_kind(docs, "Deployment")
        if d["spec"]["template"]["metadata"]["labels"].get("app.kubernetes.io/component") == "demo-serving"
    }
    for pilot in pilots:
        name = f"foss-mcp-pdf-net-demo-{pilot['family']}-{pilot['platform']}"
        assert name in demo_deployments, name
        env = {
            e["name"]: e["value"]
            for e in demo_deployments[name]["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        assert env["FOSS_MCP_FAMILY"] == pilot["family"], name
        assert env["FOSS_MCP_PLATFORM"] == pilot["platform"], name


def test_demo_mode_renders_exactly_one_shared_ingress_routing_to_every_pilot() -> None:
    docs = _render_demo()
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    ingresses = _by_kind(docs, "Ingress")
    assert len(ingresses) == 1, "expected exactly one shared Ingress for the whole demo"
    paths = {
        rule_path["path"] for rule in ingresses[0]["spec"]["rules"] for rule_path in rule["http"]["paths"]
    }
    for pilot in pilots:
        assert f"/demo/{pilot['family']}-{pilot['platform']}" in paths, pilot


def test_demo_mode_can_be_narrowed_to_a_smaller_pilot_list() -> None:
    docs = _render_demo("--set", "demo.pilots[0].family=pdf", "--set", "demo.pilots[0].platform=net")
    demo_deployments = [
        d
        for d in _by_kind(docs, "Deployment")
        if d["spec"]["template"]["metadata"]["labels"].get("app.kubernetes.io/component") == "demo-serving"
    ]
    # re-pinned by TC-551: 40 -> 32
    assert len(demo_deployments) == 1, "a narrowed demo.pilots list must not fall back to the full 32"


def _ingress_path_entries(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten every `path:` entry (dict with path/pathType/backend) across every rule of the
    one shared demo Ingress, in render order."""
    ingresses = _by_kind(docs, "Ingress")
    assert len(ingresses) == 1, "expected exactly one shared Ingress for the whole demo"
    return [rule_path for rule in ingresses[0]["spec"]["rules"] for rule_path in rule["http"]["paths"]]


def _backend_service_name(path_entry: dict[str, Any]) -> str:
    return path_entry["backend"]["service"]["name"]


# TC-669: adds a second, two-segment path shape (/demo/{family}/{platform}) alongside the
# original hyphenated shape (/demo/{family}-{platform}), both serving simultaneously from the
# same backend Service. The server itself (src/foss_mcp/mcp/routing.py's resolve_scope()) never
# reads the request path - scope comes only from deploy-time env vars - so this is a pure,
# backward-compatible routing-layer addition; the hyphenated shape is never removed.


def test_demo_ingress_serves_both_path_shapes_per_pilot_to_the_same_backend_service() -> None:
    docs = _render_demo()
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    entries = _ingress_path_entries(docs)
    by_path = {entry["path"]: entry for entry in entries}
    for pilot in pilots:
        hyphenated = f"/demo/{pilot['family']}-{pilot['platform']}"
        two_segment = f"/demo/{pilot['family']}/{pilot['platform']}"
        assert hyphenated in by_path, pilot
        assert two_segment in by_path, pilot
        hyphenated_service = _backend_service_name(by_path[hyphenated])
        two_segment_service = _backend_service_name(by_path[two_segment])
        assert hyphenated_service == two_segment_service, (
            f"both path shapes for {pilot} must point at the exact same backend Service, got "
            f"{hyphenated_service!r} vs {two_segment_service!r}"
        )


def test_demo_ingress_path_count_per_pilot_is_exactly_two() -> None:
    docs = _render_demo()
    pilots = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["ingestion"]["pilots"]
    entries = _ingress_path_entries(docs)
    # Exactly double the pilot count: nothing silently dropped (would be < 2x) or duplicated
    # (would be > 2x).
    assert len(entries) == 2 * len(pilots), (
        f"expected exactly 2 path entries per pilot ({2 * len(pilots)} total for {len(pilots)} "
        f"pilots), got {len(entries)}"
    )
    paths = [entry["path"] for entry in entries]
    assert len(paths) == len(set(paths)), "no path string should be duplicated"


def test_demo_mode_narrowed_pilot_list_still_serves_both_path_shapes() -> None:
    docs = _render_demo("--set", "demo.pilots[0].family=pdf", "--set", "demo.pilots[0].platform=net")
    entries = _ingress_path_entries(docs)
    # Exactly one narrowed pilot -> exactly 2 path entries, both shapes, same backend Service.
    assert len(entries) == 2, "a narrowed demo.pilots list must still produce exactly 2 paths"
    by_path = {entry["path"]: entry for entry in entries}
    assert "/demo/pdf-net" in by_path
    assert "/demo/pdf/net" in by_path
    assert _backend_service_name(by_path["/demo/pdf-net"]) == _backend_service_name(by_path["/demo/pdf/net"])
