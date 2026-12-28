"""G3/TC-930 (REQ-G3-020): the new, separate infra/helm/foss-mcp-pilots chart deploys all 32
pilots behind one hardened gateway, closing the five gaps infra/helm/foss-mcp (the single-pilot,
live-ingestion chart, never touched by this card) cannot safely close for a real public
deployment:

1. Every pilot pod is a one-Deployment-plus-one-Service pair named EXACTLY
   ``mcp-<family>-<platform>`` (infra/hosting/public/render.py's own ``service_name()``), image
   pinned by digest, reusing infra/helm/foss-mcp's own pod/container security context and
   resource shape.
2. The gateway's ConfigMap renders nginx.conf with an exact-match ``/mcp`` location per pilot and
   a catch-all 404 - /metrics, /readyz, /healthz are unreachable through the gateway.
3. One Ingress in front of the gateway only.
4. The gateway's NetworkPolicy admits the ingress controller's OWN namespace (values-driven),
   not only the release's own namespace; pilots admit ingress only from the gateway.
5. The gateway trusts a forwarded-client-address header only from configured, trusted CIDRs.

Every check renders the chart with the real helm binary and parses the output with PyYAML. A
missing helm binary FAILS these tests; it never skips them.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART = REPO_ROOT / "infra" / "helm" / "foss-mcp-pilots"
PILOTS_FILE = REPO_ROOT / "infra" / "hosting" / "pilots.txt"

DIGEST = "sha256:" + "ab" * 32
CONTROLLER_NAMESPACE = "ingress-nginx-test"


def _helm() -> str:
    helm = shutil.which("helm")
    if helm is None:
        pytest.fail(
            "helm is not on PATH. TC-930 requires it: source scripts/toolchain/activate.ps1, "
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


def _default_set_args() -> list[str]:
    return [
        "--set",
        f"image.digest={DIGEST}",
        "--set",
        f"networkPolicy.ingressControllerNamespace={CONTROLLER_NAMESPACE}",
    ]


def _render(*extra: str, with_defaults: bool = True) -> list[dict[str, Any]]:
    args = ["template", "pilots", str(CHART)]
    if with_defaults:
        args += _default_set_args()
    args += list(extra)
    result = _run(args)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _by_kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in docs if doc.get("kind") == kind]


def _selects(policy: dict[str, Any], labels: dict[str, str]) -> bool:
    """True when *policy*'s podSelector (matchLabels only) matches pods carrying *labels* - the
    policy's own selector may legitimately be a SUBSET of a pod's full label set (for example a
    pilot Deployment's pod template carries extra family/platform labels that a NetworkPolicy
    selecting every pilot never needs to repeat)."""
    selector = policy["spec"]["podSelector"]
    assert "matchExpressions" not in selector, "these checks read matchLabels only"
    return all(labels.get(key) == value for key, value in selector.get("matchLabels", {}).items())


def _pilots_from_file() -> list[tuple[str, str]]:
    lines = [line.strip() for line in PILOTS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [tuple(line.split("/", 1)) for line in lines]  # type: ignore[misc]


def _values_pilots() -> list[dict[str, str]]:
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    return values["pilots"]


def _nginx_conf(docs: list[dict[str, Any]]) -> str:
    configmaps = _by_kind(docs, "ConfigMap")
    matches = [cm for cm in configmaps if "nginx.conf" in cm.get("data", {})]
    assert len(matches) == 1, f"expected exactly one gateway ConfigMap with nginx.conf, got {len(matches)}"
    return matches[0]["data"]["nginx.conf"]


def _pilot_deployments(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        d
        for d in _by_kind(docs, "Deployment")
        if d["spec"]["template"]["metadata"]["labels"].get("app.kubernetes.io/component") == "pilot"
    ]


def _pilot_services(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        s
        for s in _by_kind(docs, "Service")
        if s["metadata"]["labels"].get("app.kubernetes.io/component") == "pilot"
    ]


def _gateway_deployment(docs: list[dict[str, Any]]) -> dict[str, Any]:
    deployments = [
        d
        for d in _by_kind(docs, "Deployment")
        if d["spec"]["template"]["metadata"]["labels"].get("app.kubernetes.io/component") == "gateway"
    ]
    assert len(deployments) == 1, f"expected exactly one gateway Deployment, got {len(deployments)}"
    return deployments[0]


def _gateway_service(docs: list[dict[str, Any]]) -> dict[str, Any]:
    services = [
        s
        for s in _by_kind(docs, "Service")
        if s["metadata"]["labels"].get("app.kubernetes.io/component") == "gateway"
    ]
    assert len(services) == 1, f"expected exactly one gateway Service, got {len(services)}"
    return services[0]


def test_helm_binary_resolves_and_runs() -> None:
    result = _run(["version", "--short"])
    assert result.returncode == 0, result.stderr
    assert "v3." in result.stdout, result.stdout


def test_chart_lints_clean_with_required_values() -> None:
    result = _run(["lint", str(CHART), *_default_set_args()])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 chart(s) failed" in result.stdout, result.stdout


def test_render_refuses_to_run_without_an_image_digest() -> None:
    result = _run(
        [
            "template",
            "pilots",
            str(CHART),
            "--set",
            f"networkPolicy.ingressControllerNamespace={CONTROLLER_NAMESPACE}",
        ]
    )
    assert result.returncode != 0, "rendering with no image.digest must fail"
    assert "image.digest must be set" in result.stderr, result.stderr


def test_render_refuses_to_run_without_an_ingress_controller_namespace() -> None:
    result = _run(["template", "pilots", str(CHART), "--set", f"image.digest={DIGEST}"])
    assert result.returncode != 0, "rendering with no networkPolicy.ingressControllerNamespace must fail"
    assert "networkPolicy.ingressControllerNamespace must" in result.stderr, result.stderr


# --- point 1: per-pilot Deployment + Service, named mcp-<family>-<platform>, digest-pinned ---


def test_pilots_list_matches_pilots_txt_source_of_truth() -> None:
    from_file = sorted(_pilots_from_file())
    from_values = sorted((p["family"], p["platform"]) for p in _values_pilots())
    assert from_file == from_values, (
        "values.yaml's pilots list and infra/hosting/pilots.txt have drifted apart - update one "
        "to match the other"
    )


def test_default_render_produces_exactly_32_pilot_deployments_and_services() -> None:
    docs = _render()
    assert len(_pilot_deployments(docs)) == 32
    assert len(_pilot_services(docs)) == 32


def test_one_deployment_and_service_per_pilot_named_mcp_family_platform() -> None:
    docs = _render()
    pilots = _values_pilots()
    expected_names = {f"mcp-{p['family']}-{p['platform']}" for p in pilots}
    deployment_names = {d["metadata"]["name"] for d in _pilot_deployments(docs)}
    service_names = {s["metadata"]["name"] for s in _pilot_services(docs)}
    assert deployment_names == expected_names
    assert service_names == expected_names


def test_pilot_image_is_set_by_digest_never_a_mutable_tag() -> None:
    docs = _render()
    for dep in _pilot_deployments(docs):
        image = dep["spec"]["template"]["spec"]["containers"][0]["image"]
        assert image.endswith(f"@{DIGEST}"), image
        assert ":latest" not in image, image
        # No mutable tag form (repo:tag, with a colon BEFORE the @digest) anywhere.
        repo_part = image.split("@", 1)[0]
        assert ":" not in repo_part, image


def test_pilot_pods_reuse_the_foss_mcp_pod_and_container_security_context() -> None:
    reference = yaml.safe_load(
        (REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml").read_text(encoding="utf-8")
    )
    docs = _render()
    for dep in _pilot_deployments(docs):
        spec = dep["spec"]["template"]["spec"]
        assert spec["securityContext"] == reference["podSecurityContext"], dep["metadata"]["name"]
        container = spec["containers"][0]
        assert container["securityContext"] == reference["containerSecurityContext"], dep["metadata"]["name"]


def test_pilot_pods_reuse_the_256mi_half_cpu_resource_shape() -> None:
    reference = yaml.safe_load(
        (REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml").read_text(encoding="utf-8")
    )
    docs = _render()
    for dep in _pilot_deployments(docs):
        container = dep["spec"]["template"]["spec"]["containers"][0]
        assert container["resources"] == reference["resources"], dep["metadata"]["name"]
        assert container["resources"]["requests"]["memory"] == "256Mi"
        assert container["resources"]["limits"]["cpu"] == "500m"


def test_pilot_pods_have_no_manifests_volume_initcontainer_or_pvc() -> None:
    docs = _render()
    assert _by_kind(docs, "PersistentVolumeClaim") == []
    for dep in _pilot_deployments(docs):
        spec = dep["spec"]["template"]["spec"]
        assert "initContainers" not in spec, dep["metadata"]["name"]
        volume_names = {v["name"] for v in spec.get("volumes", [])}
        assert "manifests" not in volume_names, dep["metadata"]["name"]


def test_image_pull_secrets_render_when_set_and_omitted_when_empty() -> None:
    docs_without = _render()
    for dep in _pilot_deployments(docs_without):
        assert "imagePullSecrets" not in dep["spec"]["template"]["spec"], dep["metadata"]["name"]

    docs_with = _render("--set", "imagePullSecrets[0]=my-registry-creds")
    for dep in _pilot_deployments(docs_with):
        secrets = dep["spec"]["template"]["spec"]["imagePullSecrets"]
        assert secrets == [{"name": "my-registry-creds"}], dep["metadata"]["name"]


def test_no_ingestion_job_pvc_token_or_embedding_key_anywhere_in_chart() -> None:
    docs = _render()
    assert _by_kind(docs, "Job") == [], "no ingestion Job may render in this chart"
    assert _by_kind(docs, "PersistentVolumeClaim") == [], "no PersistentVolumeClaim may render in this chart"
    assert _by_kind(docs, "Secret") == [], "no Secret may render in this chart"
    for doc in docs:
        text = yaml.safe_dump(doc).lower()
        assert "github_token" not in text, doc.get("metadata", {}).get("name")
        assert "embedding_gateway" not in text, doc.get("metadata", {}).get("name")
        assert "embedding-gateway" not in text, doc.get("metadata", {}).get("name")


def test_no_pod_is_ever_given_allowed_hosts() -> None:
    # The whole point of the mcp-<family>-<platform> single-label Service name: no pilot pod ever
    # needs FOSS_MCP_ALLOWED_HOSTS at all (infra/serve_http.py's host_is_allowed already accepts
    # any single-label Host with zero configuration).
    docs = _render()
    for dep in _pilot_deployments(docs):
        env_names = {e["name"] for e in dep["spec"]["template"]["spec"]["containers"][0].get("env", [])}
        assert "FOSS_MCP_ALLOWED_HOSTS" not in env_names, dep["metadata"]["name"]


def test_pilot_service_name_is_accepted_by_the_real_host_allowlist_check() -> None:
    """Proves the design claim directly against the real server code, not merely by inspection:
    infra/serve_http.py's own transport_security.host_is_allowed accepts every one of this
    chart's single-label Service names with an EMPTY allowed_hosts list."""
    import sys

    sys.path.insert(0, str(REPO_ROOT / "src"))
    from foss_mcp.mcp.transport_security import host_is_allowed  # noqa: PLC0415

    for family, platform in _pilots_from_file():
        name = f"mcp-{family}-{platform}"
        assert host_is_allowed(name, allowed_hosts=()), name
        assert host_is_allowed(f"{name}:8080", allowed_hosts=()), name


# --- point 2: the gateway's nginx.conf - exact-match /mcp per pilot, everything else 404 ---


def test_gateway_configmap_renders_exact_match_location_per_pilot_mcp_path() -> None:
    conf = _nginx_conf(_render())
    for family, platform in _pilots_from_file():
        hyphenated = f"location = /{family}-{platform}/mcp "
        two_segment = f"location = /{family}/{platform}/mcp "
        assert hyphenated in conf, (family, platform)
        assert two_segment in conf, (family, platform)
        # Never a prefix-match location for any pilot path - that would let /metrics etc. ride
        # along a stripped prefix exactly as infra/helm/foss-mcp's demo-ingress.yaml's own
        # pathType: Prefix does.
        assert f"location /{family}-{platform}" not in conf.replace(hyphenated, ""), (family, platform)


def test_gateway_catch_all_returns_404_for_everything_else() -> None:
    conf = _nginx_conf(_render())
    assert "location / { return 404; }" in conf


def test_gateway_locations_restrict_to_get_post_delete_only() -> None:
    conf = _nginx_conf(_render())
    location_lines = [line for line in conf.splitlines() if "proxy_pass" in line]
    assert location_lines, "expected at least one proxied location"
    for line in location_lines:
        assert "limit_except GET POST DELETE { deny all; }" in line, line


def test_gateway_configmap_sets_rate_and_connection_limits() -> None:
    conf = _nginx_conf(_render())
    assert "limit_req_zone $binary_remote_addr zone=per_client:10m rate=100r/s;" in conf
    assert "limit_req_zone $server_name zone=total_rate:1m rate=200r/s;" in conf
    assert "limit_conn_zone $binary_remote_addr zone=client_conn:10m;" in conf
    assert "limit_conn_zone $server_name zone=total_conn:1m;" in conf
    assert "limit_req zone=per_client burst=300 nodelay;" in conf
    assert "limit_conn client_conn 64;" in conf
    assert "limit_req_status 429;" in conf
    assert "limit_conn_status 429;" in conf

    conf_custom = _nginx_conf(
        _render(
            "--set",
            "gateway.rateLimit.perClientRatePerSecond=7",
            "--set",
            "gateway.rateLimit.connectionsPerClient=3",
        )
    )
    assert "rate=7r/s;" in conf_custom
    assert "limit_conn client_conn 3;" in conf_custom


def test_metrics_readyz_healthz_paths_are_never_proxied_by_the_gateway() -> None:
    conf = _nginx_conf(_render())
    # Every proxy_pass-bearing location is one of the generated, exact-match per-pilot /mcp
    # locations - confirmed structurally rather than merely by absence of a substring, since an
    # unrelated location could still legitimately contain the word "metrics" in a comment.
    location_pattern = re.compile(r"location = (\S+) \{.*?proxy_pass")
    proxied_paths = location_pattern.findall(conf)
    assert proxied_paths, "expected at least one proxied location"
    for path in proxied_paths:
        assert path.endswith("/mcp"), path
    for forbidden in ("/metrics", "/readyz", "/healthz"):
        assert forbidden not in proxied_paths
        # Nor reachable under any per-pilot prefix: no location is a prefix match, so a path like
        # /pdf-net/metrics cannot be formed into any proxied location at all.
        assert not any(p.startswith(forbidden) for p in proxied_paths)


def test_gateway_proxies_each_pilot_with_its_own_single_label_host_header() -> None:
    conf = _nginx_conf(_render())
    for family, platform in _pilots_from_file():
        service_name = f"mcp-{family}-{platform}"
        assert f"proxy_set_header Host {service_name};" in conf, (family, platform)


def test_gateway_pod_mounts_the_rendered_nginx_conf_read_only() -> None:
    docs = _render()
    gateway = _gateway_deployment(docs)
    spec = gateway["spec"]["template"]["spec"]
    container = spec["containers"][0]
    mounts = {m["mountPath"]: m for m in container["volumeMounts"]}
    assert mounts["/etc/nginx/nginx.conf"]["readOnly"] is True
    volumes = {v["name"]: v for v in spec["volumes"]}
    nginx_volume = mounts["/etc/nginx/nginx.conf"]["name"]
    assert "configMap" in volumes[nginx_volume]


def test_gateway_container_is_hardened() -> None:
    docs = _render()
    gateway = _gateway_deployment(docs)
    spec = gateway["spec"]["template"]["spec"]
    assert spec["securityContext"]["runAsNonRoot"] is True
    container = spec["containers"][0]
    sc = container["securityContext"]
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["capabilities"]["drop"] == ["ALL"]


# --- point 3: one Ingress, pointed only at the gateway ---


def test_ingress_points_only_at_the_gateway_service_never_a_pilot_service() -> None:
    docs = _render()
    ingresses = _by_kind(docs, "Ingress")
    assert len(ingresses) == 1, f"expected exactly one Ingress, got {len(ingresses)}"
    gateway_service_name = _gateway_service(docs)["metadata"]["name"]
    pilot_service_names = {s["metadata"]["name"] for s in _pilot_services(docs)}
    for rule in ingresses[0]["spec"]["rules"]:
        for path_entry in rule["http"]["paths"]:
            backend_name = path_entry["backend"]["service"]["name"]
            assert backend_name == gateway_service_name, backend_name
            assert backend_name not in pilot_service_names, backend_name


def test_ingress_wires_host_class_tls_secret_and_annotations() -> None:
    docs = _render(
        "--set",
        "ingress.host=mcp.example.org",
        "--set",
        "ingress.ingressClassName=nginx",
        "--set",
        "ingress.tls.secretName=mcp-tls",
        "--set",
        "ingress.annotations.foo=bar",
    )
    ingress = _by_kind(docs, "Ingress")[0]
    assert ingress["spec"]["ingressClassName"] == "nginx"
    assert ingress["spec"]["rules"][0]["host"] == "mcp.example.org"
    assert ingress["spec"]["tls"][0]["secretName"] == "mcp-tls"
    assert ingress["spec"]["tls"][0]["hosts"] == ["mcp.example.org"]
    assert ingress["metadata"]["annotations"]["foo"] == "bar"


def test_ingress_can_be_disabled() -> None:
    docs = _render("--set", "ingress.enabled=false")
    assert _by_kind(docs, "Ingress") == []


# --- point 4: NetworkPolicy admits the ingress controller's own namespace ---


def test_gateway_network_policy_admits_the_ingress_controller_namespace_not_just_the_release_namespace() -> (
    None
):
    docs = _render()
    policies = _by_kind(docs, "NetworkPolicy")
    gateway_labels = _gateway_deployment(docs)["spec"]["template"]["metadata"]["labels"]
    selecting = [p for p in policies if _selects(p, gateway_labels)]
    assert len(selecting) == 1, (
        f"expected exactly one NetworkPolicy selecting the gateway, got {len(selecting)}"
    )
    ingress_rules = selecting[0]["spec"]["ingress"]
    peers = [peer for rule in ingress_rules for peer in rule.get("from", [])]
    assert peers, "expected at least one ingress peer on the gateway's NetworkPolicy"
    for peer in peers:
        ns_selector = peer.get("namespaceSelector")
        assert ns_selector is not None, "the gateway's ingress peer must use a namespaceSelector"
        assert ns_selector["matchLabels"]["kubernetes.io/metadata.name"] == CONTROLLER_NAMESPACE
        # Never only a bare podSelector with no namespaceSelector - that is scoped by Kubernetes
        # to the policy's own (release) namespace only, exactly gap (3) this card closes.
    bare_pod_selector_peers = [
        peer for rule in ingress_rules for peer in rule.get("from", []) if "namespaceSelector" not in peer
    ]
    assert bare_pod_selector_peers == [], bare_pod_selector_peers


def test_gateway_network_policy_narrows_to_controller_pod_selector_when_given() -> None:
    docs = _render(
        "--set", "networkPolicy.ingressControllerPodSelector.app\\.kubernetes\\.io/name=ingress-nginx"
    )
    policies = _by_kind(docs, "NetworkPolicy")
    gateway_labels = _gateway_deployment(docs)["spec"]["template"]["metadata"]["labels"]
    selecting = [p for p in policies if _selects(p, gateway_labels)][0]
    peers = [peer for rule in selecting["spec"]["ingress"] for peer in rule.get("from", [])]
    assert len(peers) == 1, peers
    peer = peers[0]
    assert peer["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == CONTROLLER_NAMESPACE
    assert peer["podSelector"]["matchLabels"] == {"app.kubernetes.io/name": "ingress-nginx"}


def test_pilot_network_policy_admits_ingress_only_from_the_gateway_pod_selector() -> None:
    docs = _render()
    gateway_labels = _gateway_deployment(docs)["spec"]["template"]["metadata"]["labels"]
    pilot_labels = _pilot_deployments(docs)[0]["spec"]["template"]["metadata"]["labels"]
    policies = _by_kind(docs, "NetworkPolicy")
    # Exactly one policy's selector matches every pilot pod AND is not also the gateway's own
    # policy (the gateway's selector, component=gateway, cannot match a pilot pod's labels, so
    # this subset check alone already disambiguates the two).
    selecting = [p for p in policies if _selects(p, pilot_labels)]
    assert len(selecting) == 1, (
        f"expected exactly one NetworkPolicy selecting a pilot pod, got {len(selecting)}"
    )
    ingress_rules = selecting[0]["spec"]["ingress"]
    peers = [peer for rule in ingress_rules for peer in rule.get("from", [])]
    assert peers, "expected at least one ingress peer on the pilot NetworkPolicy"
    for peer in peers:
        assert "namespaceSelector" not in peer, (
            "pilots must admit ingress only from the gateway, not a namespace"
        )
        assert peer["podSelector"]["matchLabels"] == {
            "app.kubernetes.io/name": "foss-mcp-pilots",
            "app.kubernetes.io/instance": "pilots",
            "app.kubernetes.io/component": "gateway",
        }
        # The gateway's own peer selector must never be loose enough to also match a pilot pod.
        assert not all(pilot_labels.get(k) == v for k, v in peer["podSelector"]["matchLabels"].items())
    assert gateway_labels.get("app.kubernetes.io/component") == "gateway"


def test_pilot_network_policy_grants_no_internet_egress() -> None:
    docs = _render()
    pilot_labels = _pilot_deployments(docs)[0]["spec"]["template"]["metadata"]["labels"]
    policies = _by_kind(docs, "NetworkPolicy")
    selecting = [p for p in policies if _selects(p, pilot_labels)][0]
    for rule in selecting["spec"].get("egress", []):
        for peer in rule.get("to", []):
            assert peer.get("ipBlock", {}).get("cidr") not in ("0.0.0.0/0", "::/0"), rule


# --- point 5: the gateway trusts a forwarded client address only from configured CIDRs ---


def test_real_ip_trust_is_absent_without_configured_proxy_cidrs() -> None:
    conf = _nginx_conf(_render())
    assert "set_real_ip_from" not in conf
    assert "real_ip_header" not in conf


def test_real_ip_trust_is_scoped_to_configured_proxy_cidrs_only() -> None:
    conf = _nginx_conf(
        _render(
            "--set",
            "gateway.trustedProxyCidrs[0]=10.0.0.0/8",
            "--set",
            "gateway.trustedProxyCidrs[1]=192.168.1.5/32",
        )
    )
    assert "set_real_ip_from 10.0.0.0/8;" in conf
    assert "set_real_ip_from 192.168.1.5/32;" in conf
    assert "real_ip_header X-Forwarded-For;" in conf
    assert "real_ip_recursive on;" in conf
    # No blanket trust of 0.0.0.0/0 ever, even when configured - a chart default or operator typo
    # must never silently trust the whole internet.
    assert "set_real_ip_from 0.0.0.0/0;" not in conf


def test_real_ip_header_name_is_configurable() -> None:
    conf = _nginx_conf(
        _render(
            "--set",
            "gateway.trustedProxyCidrs[0]=10.0.0.0/8",
            "--set",
            "gateway.realIpHeader=X-Real-IP",
        )
    )
    assert "real_ip_header X-Real-IP;" in conf
