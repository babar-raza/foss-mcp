"""The committed classification rules, on facts shaped like the repositories the 2026-11-26 study judged."""

from __future__ import annotations

from typing import Any

import pytest
from refreshlib import classify
from refreshlib.common import load_config

from tests.refresh import support

RULES = load_config(support.REPO_ROOT, "rules")


def tree(**changes: Any) -> dict[str, Any]:
    base = {
        "files": 40,
        "source_files": 12,
        "licences": [{"path": "LICENSE", "kind": "MIT"}],
        "readme": {"path": "README.md", "bytes": 5000},
        "build_manifests": ["pyproject.toml"],
        "manifest_version": "1.0.0",
        "example_files": 3,
        "test_files": 4,
    }
    return {**base, **changes}


def facts(name: str = "Aspose.X-FOSS-for-Python", platform: str | None = "python", **changes: Any) -> dict:
    base = {
        "name": name,
        "platform": platform,
        "tree": tree(),
        "tags": ["v1"],
        "served": None,
        "registry": {"state": "published", "coordinate": "aspose-x-foss", "ecosystem": "pypi", "latest": "1"},
    }
    return {**base, **changes}


def verdict(record: dict) -> str:
    return classify.classify(record, RULES)["class"]


@pytest.mark.parametrize(
    ("name", "language", "platform"),
    [
        ("Aspose.Cells-FOSS-for-.NET", "C#", "net"),
        ("Aspose.GIS.FOSS-for-.Net", "C#", "net"),
        ("Aspose-PDF-FOSS-for-Go", "Go", "go"),
        ("Aspose.Cells-FOSS-for-Cpp", "C++", "cpp"),
        ("Aspose.Cells-FOSS-for-PHP", "PHP", "php"),
        ("Aspose.3D-FOSS-for-TypeScript", "TypeScript", "typescript"),
        ("Aspose.PSD-FOSS-for-Java", "Java", "java"),
        ("something", "Rust", "rust"),
        ("something", None, None),
    ],
)
def test_the_platform_comes_from_the_name_then_the_language(name, language, platform) -> None:
    assert classify.platform_of(name, language, RULES) == platform


def test_a_served_repository_is_served_whatever_its_files_say() -> None:
    record = facts(served={"key": "x_python", "commit": "a" * 40}, tree=None)
    assert verdict(record) == classify.SERVED


def test_the_profile_repository_and_a_wrapper_server_are_not_products() -> None:
    assert verdict(facts(name=".github", platform=None, tree=None)) == classify.NOT_A_PRODUCT
    assert verdict(facts(name="Aspose-PDF-FOSS-for-Go-MCP", platform="go")) == classify.NOT_A_PRODUCT


def test_an_unserved_platform_is_unsupported() -> None:
    assert verdict(facts(name="Aspose.Cells-FOSS-for-PHP", platform="php", tree=None)) == classify.UNSUPPORTED


def test_a_complete_repository_is_launchable_with_reasons() -> None:
    result = classify.classify(facts(), RULES)
    assert result["class"] == classify.LAUNCHABLE
    assert any("published as aspose-x-foss" in r for r in result["reasons"])
    assert result["score"] is not None


@pytest.mark.parametrize(
    ("changes", "needle"),
    [
        ({"licences": []}, "no licence file"),
        ({"licences": [{"path": "LICENSE", "kind": None}]}, "not a recognised permissive licence"),
        ({"readme": {"path": None, "bytes": 0}}, "no README"),
        ({"readme": {"path": "README.md", "bytes": 40}}, "README is 40 bytes"),
        ({"source_files": 2}, "only 2 library source files"),
    ],
)
def test_each_failed_requirement_makes_it_not_yet_and_says_why(changes, needle) -> None:
    result = classify.classify(facts(tree=tree(**changes)), RULES)
    assert result["class"] == classify.NOT_YET
    assert any(needle in r for r in result["reasons"]), result["reasons"]


def test_archived_and_forked_repositories_are_not_yet() -> None:
    assert verdict(facts(archived=True)) == classify.NOT_YET
    assert verdict(facts(fork=True)) == classify.NOT_YET


def test_no_manifest_and_no_package_cannot_be_installed() -> None:
    record = facts(tree=tree(build_manifests=[]), registry={"state": "not_found", "ecosystem": "pypi"})
    assert verdict(record) == classify.NOT_YET


def test_a_published_package_without_a_manifest_is_launchable_and_warned() -> None:
    record = facts(tree=tree(build_manifests=[]))
    result = classify.classify(record, RULES)
    assert result["class"] == classify.LAUNCHABLE
    assert any("no build manifest" in w for w in result["warnings"])


def test_an_unpublished_untagged_development_version_is_launchable_with_warnings() -> None:
    record = facts(
        tree=tree(manifest_version="0.1.0.dev0", example_files=0),
        tags=[],
        registry={"state": "not_found", "ecosystem": "pypi", "tried": ["aspose-x-foss"]},
    )
    result = classify.classify(record, RULES)
    assert result["class"] == classify.LAUNCHABLE
    joined = " | ".join(result["warnings"])
    assert "pre-release" in joined and "not published" in joined and "no tag" in joined


def test_a_registry_that_did_not_answer_is_never_read_as_unpublished() -> None:
    result = classify.classify(facts(registry={"state": "unknown", "ecosystem": "pypi"}), RULES)
    assert "publication could not be checked" in result["warnings"]


def test_a_repository_that_could_not_be_read_is_unknown_not_guessed() -> None:
    assert verdict(facts(tree=None, errors=["git ls-remote failed"])) == classify.UNKNOWN


def test_library_source_excludes_tests_examples_vendored_and_build_output() -> None:
    paths = ["src/a.cs", "tests/b.cs", "samples/c.cs", "obj/d.cs", "lib/e.cs", "vendor/f.cs", "README.md"]
    assert classify.source_files(paths, "net", RULES) == ["src/a.cs", "lib/e.cs"]
    assert classify.source_files(["a.go", "a_test.go", "_examples/b.go"], "go", RULES) == ["a.go"]
