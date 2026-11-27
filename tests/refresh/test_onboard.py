"""The onboarding edits applied to a copy of the committed files they change, checked with the same readers the
project's own tools use. The pilot is fictional, so the test keeps working after real libraries are added."""

from __future__ import annotations

import ast
import json
import re
import shlex
import shutil
from pathlib import Path

import jsonschema
import pytest
import yaml
from refreshlib import onboard
from refreshlib.common import RefreshError, chart_pilots, load_config, pilot_key

from tests.refresh import support

SETTINGS = load_config(support.REPO_ROOT, "onboarding")
FILES = (
    onboard.VALUES,
    onboard.COMPOSE,
    onboard.DOCKERFILE,
    onboard.PILOTS_PY,
    onboard.REGEN_PY,
    onboard.IDENTITY_PY,
    onboard.EXTRACTION_PY,
    "infra/hosting/pilots.txt",
    "infra/hosting/compose.yaml",
    "infra/hosting/nginx.conf",
)
COMMIT = "0123456789abcdef0123456789abcdef01234567"
REPOSITORY = "aspose-zzfixture-foss/Aspose.ZZFixture-FOSS-for-Python"
KEY = "zzfixture_python"


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    for name in FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(support.REPO_ROOT / name, target)
    return tmp_path


def new_entry(max_types: int = 617) -> dict:
    library, manifest, manual = onboard.library_block(
        REPOSITORY, COMMIT, "python", {"build_manifests": ["pyproject.toml"]}, SETTINGS, []
    )
    assert manual == []
    return onboard.pilot_entry("zzfixture", "python", library, manifest, max_types)


def literal(root: Path, relative: str, variable: str):
    for node in ast.parse((root / relative).read_text(encoding="utf-8")).body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == variable:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{variable} not found in {relative}")


def test_a_new_pilot_is_written_into_every_roster(worktree: Path) -> None:
    before = len(chart_pilots(worktree))
    entry = new_entry()
    onboard.add_chart_pilot(worktree, entry)
    port = onboard.add_compose(worktree, entry)
    onboard.add_dockerfile_copy(worktree, KEY)
    onboard.add_hosting(worktree, "zzfixture", "python")
    assert onboard.bump_pilot_count(worktree) == before + 1
    onboard.add_cohort(worktree, KEY, SETTINGS["cohort"]["python"])
    assert onboard.add_family_display(worktree, "zzfixture", "ZZFixture") is True
    assert onboard.add_family_display(worktree, "zzfixture", "ZZFixture") is False
    onboard.set_recommended_max_types(worktree, "zzfixture/python", 617)

    pilots = chart_pilots(worktree)
    assert [pilot_key(p) for p in pilots][-1] == KEY and len(pilots) == before + 1

    compose = yaml.safe_load((worktree / onboard.COMPOSE).read_text(encoding="utf-8"))
    assert "manifests-zzfixture-python" in compose["volumes"]
    tokens = shlex.split(compose["services"]["ingest-zzfixture-python"]["command"][0])
    flags = {tokens[i]: tokens[i + 1] for i in range(len(tokens) - 1) if tokens[i].startswith("--")}
    assert flags["--library-commit"] == COMMIT and flags["--max-types"] == "617"
    assert flags["--manifest-path"] == "pyproject.toml"
    serving = compose["services"]["serving-zzfixture-python"]
    assert serving["ports"] == [f"{port}:8080"]
    ports = [p for s in compose["services"].values() for p in s.get("ports", [])]
    assert len(ports) == len(set(ports))

    assert re.search(
        rf"(?m)^COPY tests/fixtures/{KEY}/api_surface\.json ",
        (worktree / onboard.DOCKERFILE).read_text(encoding="utf-8"),
    )
    hosting = yaml.safe_load((worktree / "infra/hosting/compose.yaml").read_text(encoding="utf-8"))
    assert hosting["services"]["mcp-zzfixture-python"]["environment"]["FOSS_MCP_PILOT"] == "zzfixture/python"
    names = (worktree / "infra/hosting/pilots.txt").read_text(encoding="utf-8").split()
    assert "zzfixture/python" in names and names == sorted(names)
    assert len(hosting["services"]) == len(names) + 2
    assert "location ~ ^/zzfixture/python(" in (worktree / "infra/hosting/nginx.conf").read_text(
        encoding="utf-8"
    )

    cohorts = literal(worktree, onboard.REGEN_PY, "COHORTS")
    assert KEY in cohorts["C1"]
    assert sum(KEY in members for members in cohorts.values()) == 1
    assert literal(worktree, onboard.IDENTITY_PY, "FAMILY_DISPLAY")["zzfixture"] == "ZZFixture"
    assert literal(worktree, onboard.EXTRACTION_PY, "RECOMMENDED_MAX_TYPES")["zzfixture/python"] == 617
    assert literal(worktree, onboard.PILOTS_PY, "PILOT_COUNT") == before + 1


def test_a_cohort_of_one_member_takes_another(worktree: Path) -> None:
    onboard.add_cohort(worktree, KEY, "C0")
    assert literal(worktree, onboard.REGEN_PY, "COHORTS")["C0"][-1] == KEY


def test_a_new_product_manifest_matches_the_committed_schema(tmp_path: Path) -> None:
    relative = onboard.write_product_manifest(
        tmp_path, "zzfixture", "python", REPOSITORY, "ZZFixture", SETTINGS
    )
    schema = json.loads(
        (support.REPO_ROOT / "schemas/product/product-manifest.schema.json").read_text("utf-8")
    )
    jsonschema.validate(yaml.safe_load((tmp_path / relative).read_text(encoding="utf-8")), schema)
    with pytest.raises(RefreshError, match="already exists"):
        onboard.write_product_manifest(tmp_path, "zzfixture", "python", REPOSITORY, "ZZFixture", SETTINGS)


def test_moving_a_pin_changes_only_that_pilot(worktree: Path) -> None:
    before = {pilot_key(p): p for p in chart_pilots(worktree)}
    old = before["imaging_net"]["library"]["commit"]
    changed = onboard.repin(worktree, "imaging_net", old, COMMIT)
    assert changed == [onboard.VALUES, onboard.COMPOSE]
    after = {pilot_key(p): p for p in chart_pilots(worktree)}
    assert after["imaging_net"]["library"]["commit"] == COMMIT
    assert {k: v for k, v in after.items() if k != "imaging_net"} == {
        k: v for k, v in before.items() if k != "imaging_net"
    }
    compose = (worktree / onboard.COMPOSE).read_text(encoding="utf-8")
    original = (support.REPO_ROOT / onboard.COMPOSE).read_text(encoding="utf-8")
    assert old not in compose.split("ingest-imaging-net:")[1].split("serving-imaging-net:")[0]
    assert compose.count(COMMIT) == original.count(old)


def test_a_pin_that_is_not_there_is_refused(worktree: Path) -> None:
    with pytest.raises(RefreshError, match="not found"):
        onboard.repin(worktree, "imaging_net", "f" * 40, COMMIT)


def test_platform_specific_library_fields_are_derived_or_left_to_a_person() -> None:
    def block(platform: str, tree: dict, paths: list[str] = []):  # noqa: B006
        return onboard.library_block("o/r", COMMIT, platform, tree, SETTINGS, paths)

    library, manifest, manual = block("net", {"build_manifests": ["src/A.FOSS.csproj"]})
    assert library["csproj"] == manifest == "src/A.FOSS.csproj" and library["platform"] == "dotnet"
    paths = [
        "main/java/org/aspose/psd/Image.java",
        "main/java/org/aspose/psd/io/Reader.java",
        "test/java/org/other/T.java",
    ]
    library, _, manual = block("java", {"build_manifests": ["pom.xml"]}, paths)
    assert library["javaPackages"] == "org.aspose.psd" and manual
    assert block("rust", {"build_manifests": ["Cargo.toml"], "manifest_package": "x"})[0]["crateName"] == "x"
    assert "crateName" not in block("rust", {"build_manifests": ["Cargo.toml"]})[0]
    assert any("cpp" in m for m in block("cpp", {"build_manifests": ["CMakeLists.txt"]})[2])
    library, manifest, manual = block("python", {"build_manifests": []})
    assert manifest is None and any("no build manifest" in m for m in manual)


@pytest.mark.parametrize(
    "path",
    [
        "src/a && curl x &&.csproj",
        "src/$(id).csproj",
        "src/a;b.csproj",
        "My Library/Lib.csproj",
        "a`b`.csproj",
        'a".csproj',
        "-rf.csproj",
        "a\n.csproj",
    ],
)
def test_an_upstream_path_that_could_change_a_command_is_not_written_anywhere(path: str) -> None:
    with pytest.raises(RefreshError, match="may not enter a command"):
        onboard.library_block("o/r", COMMIT, "net", {"build_manifests": [path]}, SETTINGS, [])
