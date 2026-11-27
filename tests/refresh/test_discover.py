"""Discovery offline: recorded organisation pages, API, search and registry answers, plus local upstream repos."""

from __future__ import annotations

import http.client
import json
from pathlib import Path

import pytest
import yaml
from refreshlib import classify, discover, facts, listing, net, registry
from refreshlib.common import load_config, served_index
from refreshlib.net import HttpClient, ReplayClient, Response

from tests.refresh import support


class Overlay(ReplayClient):
    """The recorded answers with some URLs overridden."""

    def __init__(self, overrides: dict[str, Response]):
        super().__init__(support.REPLAY)
        self.overrides = overrides

    def request(self, url, method="GET", accept=None):
        if f"{method} {url}" in self.overrides:
            return self.overrides[f"{method} {url}"]
        return super().request(url, method, accept)


PSD_PAGE = "GET https://github.com/orgs/aspose-psd-foss/repositories?type=all"
FONT_API = "GET https://api.github.com/orgs/aspose-font-foss/repos?per_page=100&type=public&page=1"


def test_the_recorded_organisation_page_lists_every_repository() -> None:
    result = listing.list_organisation(ReplayClient(support.REPLAY), "aspose-psd-foss")
    assert result["status"] == "listed" and result["source"] == "page"
    assert [r["name"] for r in result["repositories"]] == [
        "Aspose.PSD-FOSS-for-.NET",
        "Aspose.PSD-FOSS-for-Java",
        "Aspose.PSD-FOSS-for-Python",
    ]


def test_the_api_is_the_fallback_when_the_page_cannot_be_read() -> None:
    result = listing.list_organisation(ReplayClient(support.REPLAY), "aspose-font-foss")
    assert result["source"] == "api"
    assert [r["name"] for r in result["repositories"]] == ["Aspose.Font-FOSS-for-Python"]


def test_a_changed_page_layout_falls_back_and_never_reads_as_empty() -> None:
    http = Overlay({PSD_PAGE: Response(200, b"<html>new layout</html>")})
    result = listing.list_organisation(http, "aspose-psd-foss")
    assert result["status"] == "failed" and result["repositories"] == []
    assert any("layout" in e for e in result["errors"])


def test_a_used_up_rate_limit_marks_the_organisation_failed() -> None:
    http = Overlay({FONT_API: Response(403, b"", {"x-ratelimit-remaining": "0"})})
    result = listing.list_organisation(http, "aspose-font-foss")
    assert result["status"] == "failed"
    assert any("rate limit" in e for e in result["errors"])


def test_new_organisations_come_from_search_and_probes_and_misses_are_reported() -> None:
    config = load_config(support.REPO_ROOT, "organisations")
    config = {
        **config,
        "organisations": ["aspose-psd-foss"],
        "new_organisation_detection": {
            "search_queries": ["foss+aspose+type:org"],
            "probe_families": ["css", "video"],
        },
    }
    found = listing.find_organisations(ReplayClient(support.REPLAY), config)
    assert "aspose-cells-foss" in found["new"] and "aspose-psd-foss" not in found["new"]
    assert "aspose-total-python" in found["other_candidates"]
    assert found["errors"] == ["probe aspose-video-foss: HTTP 0"]


def test_registry_answers_are_read_from_recorded_responses() -> None:
    http = ReplayClient(support.REPLAY)
    assert registry.lookup(http, "pypi", "aspose-psd-foss")["latest"] == "26.10.0"
    assert registry.lookup(http, "pypi", "aspose-imaging-foss")["state"] == "not_found"
    assert registry.lookup(http, "nuget", "Aspose.PSD.FOSS")["state"] == "published"
    assert registry.lookup(http, "maven", "org.aspose:aspose-psd-foss")["latest"] == "26.11.0"
    go = registry.lookup(http, "go", "github.com/aspose-pdf-foss/aspose-pdf-foss-for-go")
    assert go["latest"] == "v0.18.0"
    assert registry.lookup(http, "cargo", "never-recorded")["state"] == "unknown"
    assert registry.lookup(http, "pypi", "../../etc")["state"] == "unknown"


def test_versions_order_numerically() -> None:
    assert registry.latest_of(["26.9.0", "26.11.0", "27.0.0-rc1"]) == "26.11.0"


def test_a_plain_http_request_is_refused() -> None:
    with pytest.raises(Exception, match="non-https"):
        HttpClient().get("http://example.invalid/")


@pytest.mark.parametrize(
    ("platform", "path", "text", "expected"),
    [
        (
            "python",
            "pyproject.toml",
            '[project]\nname = "aspose-x"\nversion = "0.1.0.dev0"\n',
            {"package": "aspose-x", "version": "0.1.0.dev0"},
        ),
        (
            "net",
            "src/Aspose.X.FOSS.csproj",
            "<Project><PropertyGroup><Version>2.0</Version></PropertyGroup></Project>",
            {"package": "Aspose.X.FOSS", "version": "2.0"},
        ),
        (
            "java",
            "pom.xml",
            "<project><parent><groupId>p</groupId></parent><groupId>org.aspose</groupId>"
            "<artifactId>x</artifactId><version>1.2</version></project>",
            {"package": "org.aspose:x", "version": "1.2"},
        ),
        (
            "rust",
            "Cargo.toml",
            '[package]\nname = "x"\nversion = "1.0.0"\n',
            {"package": "x", "version": "1.0.0"},
        ),
        ("go", "go.mod", "module github.com/o/x\n", {"package": "github.com/o/x", "version": None}),
        ("python", "pyproject.toml", "not toml [", {"package": None, "version": None}),
        ("typescript", "package.json", '{"name": "$(rm -rf /)"}', {"package": None, "version": None}),
    ],
)
def test_manifest_names_are_parsed_and_unsafe_ones_dropped(platform, path, text, expected) -> None:
    assert facts.parse_manifest(platform, path, text) == expected


def test_a_declarative_manifest_is_preferred_to_a_setup_script() -> None:
    rules = load_config(support.REPO_ROOT, "rules")
    paths = ["setup.py", "pyproject.toml", "tests/pyproject.toml"]
    assert facts.manifest_candidates(paths, "python", rules) == ["pyproject.toml", "setup.py"]
    projects = ["tools/Gen.csproj", "src/Aspose.X.FOSS/Aspose.X.FOSS.csproj"]
    assert facts.manifest_candidates(projects, "net", rules)[0] == "src/Aspose.X.FOSS/Aspose.X.FOSS.csproj"


def build_world(tmp_path: Path) -> tuple[Path, Path]:
    """A tool repository configured with two organisations (one served library) and local upstream repos."""
    repo, upstream = tmp_path / "repo", tmp_path / "upstream"
    support.copy_config(repo)
    config = yaml.safe_load((repo / "config/discovery/organisations.yaml").read_text(encoding="utf-8"))
    config["organisations"] = ["aspose-psd-foss"]
    config["new_organisation_detection"] = {"search_queries": [], "probe_families": []}
    (repo / "config/discovery/organisations.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    owner = upstream / "aspose-psd-foss"
    python_head = support.make_repo(
        owner / "Aspose.PSD-FOSS-for-Python",
        {
            "LICENSE": support.MIT,
            "README.md": support.README,
            **{f"src/psd/m{i}.py": "X = 1\n" for i in range(6)},
            "tests/test_a.py": "",
            "examples/a.py": "",
        },
    )
    java = owner / "Aspose.PSD-FOSS-for-Java"
    support.make_repo(
        java,
        {
            "LICENSE": support.MIT,
            "README.md": support.README,
            "pom.xml": "<project><groupId>org.aspose</groupId><artifactId>aspose-psd-foss</artifactId>"
            "<version>26.11.0</version></project>",
            **{f"src/main/java/org/aspose/psd/C{i}.java": "class C {}" for i in range(6)},
        },
    )
    support.git(java, "tag", "v26.11.0")
    support.make_repo(owner / "Aspose.PSD-FOSS-for-.NET", {"README.md": "short", "src/A.cs": "class A {}"})
    (repo / "infra/helm/foss-mcp").mkdir(parents=True)
    (repo / "infra/helm/foss-mcp/values.yaml").write_text(
        support.chart([("psd", "python", "aspose-psd-foss/Aspose.PSD-FOSS-for-Python", python_head)]),
        encoding="utf-8",
    )
    return repo, upstream


def test_a_discovery_run_classifies_and_a_second_run_reports_what_changed(tmp_path: Path) -> None:
    repo, upstream = build_world(tmp_path)
    http, git = ReplayClient(support.REPLAY), support.local_git(upstream)
    first = discover.run(repo, http, git, tmp_path / "scratch", workers=1)
    classes = {k.split("/")[1]: v["classification"]["class"] for k, v in first["repositories"].items()}
    assert classes == {
        "Aspose.PSD-FOSS-for-Python": classify.SERVED,
        "Aspose.PSD-FOSS-for-Java": classify.LAUNCHABLE,
        "Aspose.PSD-FOSS-for-.NET": classify.NOT_YET,
    }
    assert first["complete"], first["errors"]
    assert discover.changes(None, first) == []
    assert discover.changes(first, first) == []
    assert discover.changes(discover.project(first), first) == []

    java = upstream / "aspose-psd-foss/Aspose.PSD-FOSS-for-Java"
    support.commit(java, {"src/main/java/org/aspose/psd/New.java": "class New {}"}, "more")
    support.git(java, "tag", "v26.12.0")
    net = upstream / "aspose-psd-foss/Aspose.PSD-FOSS-for-.NET"
    support.commit(
        net,
        {
            "LICENSE": support.MIT,
            "README.md": support.README,
            "src/P.csproj": "<Project/>",
            **{f"src/B{i}.cs": "class B {}" for i in range(6)},
        },
        "ready",
    )
    second = discover.run(repo, http, git, tmp_path / "scratch", first, workers=1)
    kinds = {(c["kind"], c["subject"].split("/")[1]) for c in discover.changes(first, second)}
    assert ("new_commits", "Aspose.PSD-FOSS-for-Java") in kinds
    assert ("new_tags", "Aspose.PSD-FOSS-for-Java") in kinds
    assert ("new_launchable", "Aspose.PSD-FOSS-for-.NET") in kinds
    assert ("classification_changed", "Aspose.PSD-FOSS-for-.NET") in kinds
    text = discover.report(second, discover.changes(first, second), "the previous run")
    assert "new_launchable" in text and "psd_java" in text
    json.dumps(second)


def test_an_unlisted_organisation_keeps_its_entries_and_is_not_removal(tmp_path: Path) -> None:
    repo, upstream = build_world(tmp_path)
    git = support.local_git(upstream)
    first = discover.run(repo, ReplayClient(support.REPLAY), git, tmp_path / "s", workers=1)
    broken = Overlay({PSD_PAGE: Response(0)})
    second = discover.run(repo, broken, git, tmp_path / "s", first, workers=1)
    assert not second["complete"]
    assert set(second["repositories"]) == set(first["repositories"])
    assert all(r["stale"] for r in second["repositories"].values())
    kinds = {c["kind"] for c in discover.changes(first, second)}
    assert "incomplete" in kinds
    assert not kinds & {"removed_repository", "served_missing", "organisation_removed"}


def test_a_served_repository_that_disappears_is_reported(tmp_path: Path) -> None:
    repo, upstream = build_world(tmp_path)
    values = repo / "infra/helm/foss-mcp/values.yaml"
    values.write_text(values.read_text(encoding="utf-8").replace("for-Python", "for-Gone"), encoding="utf-8")
    assert list(served_index(repo)) == ["aspose-psd-foss/aspose.psd-foss-for-gone"]
    run = discover.run(
        repo, ReplayClient(support.REPLAY), support.local_git(upstream), tmp_path / "s", workers=1
    )
    assert run["served_missing"] == ["aspose-psd-foss/Aspose.PSD-FOSS-for-Gone"]
    assert [c["kind"] for c in discover.changes(None, run)] == ["served_missing"]


def test_the_committed_organisation_list_matches_its_own_pattern() -> None:
    config = load_config(support.REPO_ROOT, "organisations")
    names = config["organisations"]
    assert len(names) == len(set(names))
    assert all(classify.family_of(o) for o in names)
    display = load_config(support.REPO_ROOT, "onboarding")["family_display"]
    assert {classify.family_of(o) for o in names} <= {str(k) for k in display}


def test_every_served_repository_belongs_to_a_watched_organisation() -> None:
    watched = {o.casefold() for o in load_config(support.REPO_ROOT, "organisations")["organisations"]}
    owners = {key.split("/", 1)[0] for key in served_index(support.REPO_ROOT)}
    assert owners <= watched, owners - watched


def test_git_takes_no_configuration_or_password_file_from_the_callers_environment(monkeypatch) -> None:
    for name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_PARAMETERS"):
        monkeypatch.setenv(name, "http.extraHeader=Authorization: x")
    monkeypatch.setenv("XDG_CONFIG_HOME", "somewhere")
    environment = net.Git().environment()
    assert sorted(k for k in environment if k.startswith("GIT_CONFIG")) == [
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_NOSYSTEM",
    ]
    assert "XDG_CONFIG_HOME" not in environment
    assert environment["HOME"] == net.NO_HOME and not Path(net.NO_HOME).exists()


def test_a_broken_answer_is_reported_as_no_answer_and_never_crashes_the_run(monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(net.urllib.request, "urlopen", broken)
    assert net.HttpClient(retries=0).get("https://example.invalid/").status == 0


def test_a_search_answer_that_is_not_a_result_list_marks_the_run_incomplete() -> None:
    class Page(net.HttpClient):
        def request(self, url, method="GET", accept=None):
            return net.Response(200, b"<html>maintenance</html>")

    config = {"org_pattern": "^aspose-x-foss$", "organisations": [], "new_organisation_detection": {}}
    config["new_organisation_detection"] = {"search_queries": ["q"]}
    found = listing.find_organisations(Page(), config)
    assert found["new"] == {} and "no result list" in found["errors"][0]
    assert listing.list_organisation(Page(), "aspose-x-foss")["status"] == "failed"
