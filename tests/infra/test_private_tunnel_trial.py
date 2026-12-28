"""Tests for scripts/hosting/private_tunnel_trial.py and its render.py key-gate extension (G3/TC-931).

Pure and offline: no live docker, no network. Everything that would otherwise shell out (docker/compose,
HTTP, sleep, the clock) goes through the script's own ``Deps`` and is replaced here with fakes, matching
``scripts/release/public_url_proof.py``'s own convention of an injectable ``Deps`` the tests replace.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PUBLIC_DIR = REPO_ROOT / "infra" / "hosting" / "public"
SCRIPT_PATH = REPO_ROOT / "scripts" / "hosting" / "private_tunnel_trial.py"
PILOTS_TXT = PUBLIC_DIR.parent / "pilots.txt"


def _load_module(path: Path, name: str) -> Any:
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _render() -> Any:
    return _load_module(PUBLIC_DIR / "render.py", "_tc931_test_render")


def _trial() -> Any:
    return _load_module(SCRIPT_PATH, "_tc931_test_private_tunnel_trial")


def _pilots() -> list[str]:
    return _render().load_pilots()


# ---------------------------------------------------------------------------------------------------------------
# render.render_nginx: the default path is untouched; the keyed path is additive and structurally correct.
# ---------------------------------------------------------------------------------------------------------------


def test_default_render_is_byte_identical_to_the_real_committed_nginx_conf():
    render = _render()
    pilots = _pilots()
    committed = (PUBLIC_DIR / "nginx.conf").read_bytes()
    rendered = render.render_nginx(pilots).encode("utf-8")
    assert rendered == committed, "render_nginx(pilots) with no key must be byte-identical to nginx.conf"


def test_keyed_render_key_check_precedes_the_404_catchall_and_every_pilot_location():
    render = _render()
    pilots = _pilots()
    text = render.render_nginx(pilots, required_key="some-test-key")
    check_index = text.index("return 401;")
    catchall_index = text.index("location / { return 404; }")
    assert check_index < catchall_index, "the key check must come before the 404 catch-all"
    location_indices = [m.start() for m in re.finditer(r"location = \S+/mcp", text)]
    assert location_indices, "the render must still produce per-pilot /mcp locations"
    assert all(check_index < idx for idx in location_indices), (
        "the key check must come before every per-pilot /mcp location"
    )


def test_keyed_render_literal_key_appears_only_in_the_map_directive():
    render = _render()
    pilots = _pilots()
    key = "literal-test-key-xyz"
    text = render.render_nginx(pilots, required_key=key)
    lines_with_key = [line for line in text.splitlines() if key in line]
    assert len(lines_with_key) == 1, f"the literal key must appear exactly once, got {lines_with_key}"
    (only_line,) = lines_with_key
    assert only_line.strip().startswith("map "), (
        f"the key must appear in the map directive, got {only_line!r}"
    )
    assert "log_format" not in only_line and "access_log" not in only_line


def test_changing_the_key_argument_changes_only_the_map_line():
    render = _render()
    pilots = _pilots()
    text_a = render.render_nginx(pilots, required_key="key-value-a").splitlines()
    text_b = render.render_nginx(pilots, required_key="key-value-b").splitlines()
    assert len(text_a) == len(text_b), "changing the key must not add or remove lines"
    differing = [(a, b) for a, b in zip(text_a, text_b, strict=True) if a != b]
    assert len(differing) == 1, f"expected exactly one differing line, got {differing}"
    (a, b) = differing[0]
    assert a.strip().startswith("map ") and b.strip().startswith("map ")
    assert "key-value-a" in a and "key-value-b" in b


def test_keyed_render_gates_metrics_and_readyz_behind_the_same_catchall():
    render = _render()
    pilots = _pilots()
    text = render.render_nginx(pilots, required_key="some-test-key")
    # /metrics and /readyz have no location of their own in either render: they fall through to "location /".
    assert not re.search(r"location[^\n]*(metrics|readyz)", text)
    # No new location was added; only the if-guard and the map.
    without_key = render.render_nginx(pilots)
    locations_without = re.findall(r"(?m)^[ \t]*location\b", without_key)
    locations_with = re.findall(r"(?m)^[ \t]*location\b", text)
    assert len(locations_without) == len(locations_with), "the key gate must add no new location"


def test_render_main_never_passes_a_key_and_check_still_passes():
    render = _render()
    assert render.main(["--check"]) == 0


# ---------------------------------------------------------------------------------------------------------------
# --key-file: absolute, outside the repository; generated if missing, read as-is if present.
# ---------------------------------------------------------------------------------------------------------------


def test_resolve_key_file_refuses_a_relative_path():
    trial = _trial()
    with pytest.raises(trial.Refused, match="absolute"):
        trial.resolve_key_file("relative/key.txt")


def test_resolve_key_file_refuses_a_path_inside_the_repository(tmp_path: Path):
    trial = _trial()
    with pytest.raises(trial.Refused, match="outside this repository"):
        trial.resolve_key_file(str(REPO_ROOT / "some-key.txt"))


def test_resolve_key_file_accepts_an_absolute_path_outside_the_repository(tmp_path: Path):
    trial = _trial()
    candidate = tmp_path / "key.txt"
    resolved = trial.resolve_key_file(str(candidate))
    assert resolved == candidate.resolve()


def test_load_or_generate_key_generates_and_writes_with_no_trailing_newline(tmp_path: Path):
    trial = _trial()
    path = tmp_path / "subdir" / "key.txt"
    key, generated = trial.load_or_generate_key(path, token_factory=lambda: "generated-key-value")
    assert generated is True
    assert key == "generated-key-value"
    assert path.read_bytes() == b"generated-key-value"  # no trailing newline


def test_load_or_generate_key_reads_an_existing_file_as_is_and_does_not_regenerate(tmp_path: Path):
    trial = _trial()
    path = tmp_path / "key.txt"
    path.write_text("already-there", encoding="utf-8")
    calls = []
    key, generated = trial.load_or_generate_key(path, token_factory=lambda: calls.append(1) or "new")
    assert key == "already-there"
    assert generated is False
    assert calls == [], "an existing key file must never be regenerated"


# ---------------------------------------------------------------------------------------------------------------
# the keyed nginx.conf and the compose override, both written outside the repository
# ---------------------------------------------------------------------------------------------------------------


def test_write_keyed_nginx_refuses_a_path_inside_the_repository():
    trial = _trial()
    with pytest.raises(trial.Refused, match="outside this repository"):
        trial.write_keyed_nginx(REPO_ROOT / "infra" / "hosting" / "public" / "nginx.conf", _pilots(), "a-key")


def test_write_keyed_nginx_writes_the_keyed_render(tmp_path: Path):
    trial = _trial()
    path = tmp_path / "nginx.conf"
    written = trial.write_keyed_nginx(path, _pilots(), "a-written-key")
    assert written == path.resolve()
    content = path.read_text(encoding="utf-8")
    assert "a-written-key" in content
    assert content == trial.keyed_nginx_text(_pilots(), "a-written-key")


def test_override_compose_text_only_changes_the_gateway_nginx_mount(tmp_path: Path):
    trial = _trial()
    nginx_path = tmp_path / "nginx.conf"
    text = trial.override_compose_text(nginx_path)
    assert text.startswith("services:\n  gateway:\n    volumes:\n")
    assert f"{nginx_path.as_posix()}:/etc/nginx/nginx.conf:ro" in text
    # No other service and no other gateway field is named.
    assert "mcp-" not in text
    assert "image:" not in text and "ports:" not in text


def test_write_override_compose_refuses_a_path_inside_the_repository(tmp_path: Path):
    trial = _trial()
    with pytest.raises(trial.Refused, match="outside this repository"):
        trial.write_override_compose(
            REPO_ROOT / "infra" / "hosting" / "public" / "compose.yaml", tmp_path / "n.conf"
        )


# ---------------------------------------------------------------------------------------------------------------
# the proof matrix: 32 pilots' four prefixes, plus the two generic unrouted paths
# ---------------------------------------------------------------------------------------------------------------


def test_proof_cases_covers_every_pilot_prefix_plus_the_two_generic_paths():
    trial = _trial()
    render = _render()
    pilots = _pilots()
    cases = trial.proof_cases(pilots)
    mcp_cases = [c for c in cases if c.kind == "mcp"]
    probe_cases = [c for c in cases if c.kind == "probe"]
    assert len(mcp_cases) == len(pilots) * 4
    assert {c.path for c in probe_cases} == {"/metrics", "/readyz"}
    assert len(cases) == len(mcp_cases) + len(probe_cases)
    # Every pilot's own four prefixes are present, each ending in /mcp.
    expected_paths = {f"{prefix}/mcp" for pilot in pilots for prefix in render.public_prefixes(pilot)}
    assert {c.path for c in mcp_cases} == expected_paths


def test_initialize_request_body_is_a_real_jsonrpc_initialize_call():
    trial = _trial()
    payload = json.loads(trial.initialize_request_body())
    assert payload["method"] == "initialize"
    assert payload["jsonrpc"] == "2.0"
    assert "protocolVersion" in payload["params"]


def test_run_matrix_passes_when_the_gate_behaves_correctly():
    trial = _trial()
    pilots = ["pdf/python", "cells/go"]

    def honest_send(method, url, headers, body):
        key = headers.get(trial.KEY_HEADER)
        if key != "the-real-key":
            return trial.Reply(401)
        if url.rstrip("/").endswith(("/metrics", "/readyz")):
            return trial.Reply(404)
        return trial.Reply(200)

    reasons = trial.run_matrix(honest_send, "http://127.0.0.1:9999", pilots, "the-real-key")
    assert reasons == []


def test_run_matrix_flags_a_gate_that_lets_an_unheadered_request_through():
    trial = _trial()
    pilots = ["pdf/python"]

    def leaky_send(method, url, headers, body):
        return trial.Reply(200)  # never refuses anything

    reasons = trial.run_matrix(leaky_send, "http://127.0.0.1:9999", pilots, "the-real-key")
    assert any("no key header" in r for r in reasons)
    assert any("wrong key" in r for r in reasons)


def test_run_matrix_flags_a_gate_that_never_admits_the_real_key():
    trial = _trial()
    pilots = ["pdf/python"]

    def stuck_send(method, url, headers, body):
        return trial.Reply(401)  # always refuses, even with the real key

    reasons = trial.run_matrix(stuck_send, "http://127.0.0.1:9999", pilots, "the-real-key")
    assert any("still 401" in r for r in reasons)


def test_run_matrix_flags_a_probe_path_that_the_real_key_newly_routes():
    trial = _trial()
    pilots = ["pdf/python"]

    def opens_new_route_send(method, url, headers, body):
        key = headers.get(trial.KEY_HEADER)
        if key != "the-real-key":
            return trial.Reply(401)
        return trial.Reply(200)  # /metrics and /readyz must stay 404, not become reachable

    reasons = trial.run_matrix(opens_new_route_send, "http://127.0.0.1:9999", pilots, "the-real-key")
    assert any("expected 404" in r for r in reasons)


def test_run_matrix_never_mentions_the_key_value_in_its_reasons():
    trial = _trial()
    pilots = ["pdf/python"]

    def leaky_send(method, url, headers, body):
        return trial.Reply(200)

    reasons = trial.run_matrix(leaky_send, "http://127.0.0.1:9999", pilots, "super-secret-value")
    assert not any("super-secret-value" in r for r in reasons)


# ---------------------------------------------------------------------------------------------------------------
# the read-only existing-container/project check
# ---------------------------------------------------------------------------------------------------------------


def test_parse_ps_output_splits_name_state_and_project_and_skips_blank_lines():
    trial = _trial()
    output = "mcp-pdf-python\trunning\tfoss-mcp-trial-ab12\n\nmcp-gateway\texited\tfoss-mcp-trial-ab12\n"
    infos = trial.parse_ps_output(output)
    assert infos == [
        trial.ContainerInfo("mcp-pdf-python", "running", "foss-mcp-trial-ab12"),
        trial.ContainerInfo("mcp-gateway", "exited", "foss-mcp-trial-ab12"),
    ]


def test_find_existing_blocks_start_only_when_something_is_actually_running():
    trial = _trial()
    pilots = ["pdf/python"]
    containers = [
        trial.ContainerInfo("mcp-pdf-python", "running", ""),
        trial.ContainerInfo("some-unrelated-container", "running", ""),
    ]
    report = trial.find_existing(containers, pilots)
    assert report.present == ["mcp-pdf-python"]
    assert report.running == ["mcp-pdf-python"]
    assert report.blocks_start is True


def test_find_existing_reports_present_but_not_running_for_exited_containers():
    trial = _trial()
    pilots = ["pdf/python"]
    containers = [trial.ContainerInfo("mcp-gateway", "exited", "")]
    report = trial.find_existing(containers, pilots)
    assert report.present == ["mcp-gateway"]
    assert report.running == []
    assert report.blocks_start is False


def test_find_existing_catches_a_container_under_this_runs_own_project_prefix_by_label_alone():
    trial = _trial()
    pilots = ["pdf/python"]
    containers = [trial.ContainerInfo("totally-unrelated-name", "running", "foss-mcp-trial-deadbeef")]
    report = trial.find_existing(containers, pilots, project_prefix="foss-mcp-trial-")
    assert report.present == ["totally-unrelated-name"]
    assert report.projects == ["foss-mcp-trial-deadbeef"]
    assert report.blocks_start is True


def test_find_existing_ignores_a_project_with_a_different_prefix():
    trial = _trial()
    pilots = ["pdf/python"]
    containers = [trial.ContainerInfo("some-name", "running", "foss-mcp-proof-abc")]
    report = trial.find_existing(containers, pilots, project_prefix="foss-mcp-trial-")
    assert report.present == []
    assert report.blocks_start is False


# ---------------------------------------------------------------------------------------------------------------
# discovering the gateway's port and the tunnel's public URL from docker/compose text output
# ---------------------------------------------------------------------------------------------------------------


def test_discover_port_reads_the_loopback_host_port():
    trial = _trial()
    assert trial.discover_port("0.0.0.0:0\n127.0.0.1:54321\n") == 54321


def test_discover_port_returns_none_when_nothing_matches():
    trial = _trial()
    assert trial.discover_port("") is None
    assert trial.discover_port("0.0.0.0:8080\n") is None


def test_discover_port_rejects_an_out_of_range_port():
    trial = _trial()
    assert trial.discover_port("127.0.0.1:70000\n") is None


def test_extract_tunnel_url_finds_the_quick_tunnel_hostname_among_noise():
    trial = _trial()
    logs = "some startup noise\nINF +--------------------------+\nhttps://brave-river-otter.trycloudflare.com\nmore\n"
    assert trial.extract_tunnel_url(logs) == "https://brave-river-otter.trycloudflare.com"


def test_extract_tunnel_url_returns_none_before_a_url_appears():
    trial = _trial()
    assert trial.extract_tunnel_url("still starting up, no url yet") is None


# ---------------------------------------------------------------------------------------------------------------
# command construction: project naming and the exact compose invocations
# ---------------------------------------------------------------------------------------------------------------


def test_project_name_uses_the_trial_prefix_distinct_from_public_url_proof():
    trial = _trial()
    name = trial.project_name("abcd1234")
    assert name == "foss-mcp-trial-abcd1234"
    assert not name.startswith("foss-mcp-proof-")


def test_compose_command_includes_both_compose_files_but_not_the_tunnel_by_default(tmp_path: Path):
    trial = _trial()
    env_file = tmp_path / "trial.env"
    override = tmp_path / "override.yaml"
    command = trial.compose_command("foss-mcp-trial-x", env_file, override, "up", "-d", "--wait")
    assert command[:3] == ["compose", "-p", "foss-mcp-trial-x"]
    assert "--env-file" in command and str(env_file) in command
    assert str(trial.COMPOSE_FILE) in command
    assert str(override) in command
    assert str(trial.TUNNEL_FILE) not in command
    assert command[-3:] == ["up", "-d", "--wait"]


def test_compose_command_adds_the_tunnel_file_only_when_asked(tmp_path: Path):
    trial = _trial()
    env_file = tmp_path / "trial.env"
    override = tmp_path / "override.yaml"
    command = trial.compose_command("foss-mcp-trial-x", env_file, override, "up", "-d", tunnel=True)
    assert str(trial.TUNNEL_FILE) in command


def test_teardown_command_is_a_down_with_volumes_and_remove_orphans(tmp_path: Path):
    trial = _trial()
    env_file = tmp_path / "trial.env"
    override = tmp_path / "override.yaml"
    command = trial.teardown_command("foss-mcp-trial-x", env_file, override, False)
    assert command[-3:] == ["down", "--volumes", "--remove-orphans"]


# ---------------------------------------------------------------------------------------------------------------
# main(): argument refusals and the dry-run path, fully offline
# ---------------------------------------------------------------------------------------------------------------


def test_main_refuses_a_relative_key_file_without_touching_docker():
    trial = _trial()

    def no_docker(*args, **kwargs):
        raise AssertionError("docker must not be invoked when the key file is refused")

    deps = trial.Deps(run=no_docker)
    code = trial.main(["--key-file", "relative/key.txt", "--image", "img:tag"], deps=deps)
    assert code == 2


def test_main_dry_run_prints_commands_and_touches_nothing(tmp_path: Path, capsys):
    trial = _trial()
    key_file = tmp_path / "key.txt"
    code = trial.main(["--key-file", str(key_file), "--dry-run", "--run-id", "fixedid"])
    assert code == 0
    out = capsys.readouterr().out
    assert "docker compose -p foss-mcp-trial-fixedid" in out
    assert not key_file.exists(), "a dry run must write nothing, not even the key file"


def test_main_refuses_to_start_when_something_is_already_running(tmp_path: Path):
    trial = _trial()

    def fake_run(cmd, **kwargs):
        class Proc:
            returncode = 0
            stdout = "mcp-pdf-python\trunning\t\n"
            stderr = ""

        assert cmd[:2] == ["docker", "ps"], "must only read-only list containers before refusing"
        return Proc()

    deps = trial.Deps(run=fake_run)
    key_file = tmp_path / "key.txt"
    code = trial.main(["--key-file", str(key_file), "--image", "img:tag", "--run-id", "fixedid"], deps=deps)
    assert code == 2
    assert not key_file.exists(), "a refused run must not even generate the key"
