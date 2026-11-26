"""G3/TC-354: the committed infra/demo-manifests/ tree is complete, well-formed, lean and free of credentials.

Offline: reads only the committed tree and the chart's values.yaml. No cluster, no docker, no network.

The standalone demo image bakes this tree in, so it must hold what the validated 32-pilot cluster serves: per
pilot the pointer, ONE generation the pointer names (with real lexical content), and the sidecars the server
reads from the manifests root. A C++ pilot has no package-registry sidecar by design (there is no registry
coordinate to verify, and the cluster never writes one), so that one sidecar is required for every other pilot
and must be absent for a cpp pilot - a stale file there would claim a verification that never ran.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"

sys.path.insert(0, str(RELEASE_DIR))

import compact_demo_manifests as compact  # noqa: E402
import snapshot_demo_from_cluster as snapshot  # noqa: E402

from tests.deploy.test_compact_demo_manifests import (  # noqa: E402
    LEAN_CEILING_BYTES,
    budget_is_within_the_lean_ceiling,
)

# re-pinned by TC-551: 40 -> 32
EXPECTED_PILOTS = 32
# The platform key (as the chart names it) of the pilots that have no package-registry sidecar.
NO_REGISTRY_PLATFORM = "cpp"
# Measured 18,091,213 bytes (17.3 MiB) at TC-354: 40 generations (17,501,743 bytes) plus 115 sidecars
# (586,028 bytes) plus 40 pointers. The bound carries about 25% headroom.
# Re-pinned 2026-10-14 (TC-503, rev-b487453): total 28_069_555 bytes (median generation 577_817, largest 2_944_920), grown by complete
# API extraction plus quantised vectors for verified-example chunks. The bound carries about 5% headroom.
# Re-measured 2026-10-17 on the supervisor data commit 58ba5861 (cluster re-ingest of all 32 pilots on rev-e4a6ada): 41,687,973 bytes over 32 scopes. The tree grew
# because thirteen pilots now hold their WHOLE public surface (pdf/java 1,239 types, pdf/typescript 1,333 types and 3,060 functions, pdf/net 901
# types) instead of a 300-type cap. Measurement x 1.05 rounded up to the next 10,000, the same value as test_compact_demo_manifests.py.
# Re-measured 2026-10-21 (TC-536) on the committed tree after the supervisor's final re-ingest of all 32 pilots (commit
# ad8c2329, image revision rev-9993ea85, Round 3 cards TC-557 to TC-566): total 41_732_902 bytes. The tree grew further
# because Round 3 renders per-member documentation text for every pilot, not only the 13 pilots TC-553 already measured.
# Same rule (measurement x 1.05 rounded up to the next 10,000) and the same value as test_compact_demo_manifests.py.
# re-pinned by TC-536: 43_780_000 -> 43_820_000
# re-pinned by TC-848: 43_820_000 -> 44_470_000. Cohort C1 (11 python pilots) was regenerated with gateway 4096-dim example vectors
# (they were 64-dim hashing vectors): the committed tree measured 44_463_527 bytes (generation files, pointers and sidecars; the
# compaction's own scope-only total is 41_804_884). The usual measurement x 1.05 would be 46_686_703 and would exceed the operator's
# 45_000_000 lean ceiling, which a worker never raises, so this budget is the measurement rounded up to the next 10_000 and stays
# under the ceiling with 530_000 bytes of room. Pilots still holding 64-dim vectors will add vector bytes when they are regenerated.
# re-pinned by TC-849: 44_470_000 -> 46_380_000. Cohort C2 (pdf, slides, words, cells, email and 3d, all .NET) was regenerated with
# gateway 4096-dim example vectors (they were 64-dim hashing vectors, 57 points of 64 floats become 55 points of 4096 floats): the committed
# tree measured 46_375_638 bytes (46_180_646 before the authored pdf/net and 3d/net examples and the two cells/net PDF examples TC-867 made publishable). Same rule as TC-848: the measurement rounded up to the next 10_000 (the usual x 1.05 would be
# 48_694_420, which the 55_000_000 ceiling would allow but which would leave the budget loose by 2.3 MB). Pilots still holding 64-dim
# vectors (cohorts C3 to C5) will add vector bytes when they are regenerated.
# re-pinned by TC-850: 46_380_000 -> 47_680_000. Cohort C3 (pdf, slides, cells and 3d, all Java) was regenerated with gateway 4096-dim
# example vectors (they were 64-dim hashing vectors): the committed tree measured 47_670_411 bytes (generation files, pointers and
# sidecars; the compaction's own scope-only total is 45_011_768). Same rule as TC-848/TC-849: the measurement rounded up to the next
# 10_000 (the usual x 1.05 would be 50_054_932, which the 55_000_000 ceiling would allow but would leave the budget loose by 2.4 MB).
# Pilots still holding 64-dim vectors (cohorts C4 and C5) will add vector bytes when they are regenerated.
# re-pinned by TC-851: 47_680_000 -> 48_420_000. Cohort C4 (pdf, cells and 3d, all TypeScript) was regenerated with gateway 4096-dim
# example vectors (they were 64-dim hashing vectors) and one authored example more per pilot: the committed tree measured 48_414_308
# bytes (generation files, pointers and sidecars; the compaction's own scope-only total is 45_755_665). Same rule as TC-848/TC-849/TC-850:
# the measurement rounded up to the next 10_000 (the usual x 1.05 would be 50_835_023, which the 55_000_000 ceiling would allow but
# would leave the budget loose by 2.4 MB). Pilots still holding 64-dim vectors (cohort C5) will add vector bytes when regenerated.
# re-pinned by TC-852: 48_420_000 -> 50_380_000. Cohort C5 (pdf/go, cells/go, cells/rust, pdf/cpp, cells/cpp, slides/cpp and email/cpp), the
# last cohort, was regenerated with gateway 4096-dim example vectors (they were 64-dim hashing vectors): the committed tree measured
# 50_376_778 bytes (generation files, pointers and sidecars). Same rule as TC-848..TC-851: the measurement rounded up to the next
# 10_000 (the usual x 1.05 would be 52_895_617, which the 55_000_000 ceiling would allow but would leave the budget loose by 2.5 MB).
# No pilot holds 64-dim vectors any more, so no later regeneration adds vector bytes; the margin under the ceiling is 4_623_222 bytes.
# re-pinned by TC-853: 50_380_000 -> 50_680_000. tex/python was re-pinned at the upstream release 26.11.1 (07db3203) and regenerated with
# gateway 4096-dim example vectors: 47 chunks (was 32), 9 example vector points (was 1), 31 symbols (was 25), and fresh product-reference,
# package-registry and recent-releases sidecars (the product-reference one now carries the 26.11.1 README and install_served_version): the
# committed tree measured 50_677_414 bytes (generation files, pointers and sidecars). Same rule as TC-848..TC-852: the measurement rounded up
# to the next 10_000. The margin under the 55_000_000 lean ceiling is 4_322_586 bytes (4_320_000 from the budget).
# re-pinned by TC-868: 50_680_000 -> 50_690_000. imaging/net (cohort C0) was regenerated with honest verification levels: the committed tree
# measured 50_680_690 bytes (generation files, pointers and sidecars; the one imaging/net generation file grew from 130_228 to 132_214
# bytes, from a committed 50_678_704). Same rule as TC-848..TC-853: the measurement rounded up to the
# next 10_000. The margin under the 55_000_000 lean ceiling is 4_319_310 bytes (4_310_000 from the budget).
# re-pinned by TC-869: 50_690_000 -> 50_780_000. The final re-measure: all 32 baked pilots are 4096-dim, the committed tree measures
# 50_680_690 bytes (generation files, pointers and sidecars). The measurement rounded up to the next 10_000 is 50_690_000 (9_310 bytes of
# slack, too little for one more authored example at about 33 KB per 4096-dim example point), so the final budget keeps about 100 KB of
# headroom for the next regeneration: 50_780_000, 99_310 bytes above the measured tree and 4_220_000 below the 55_000_000 lean ceiling.
# re-pinned by TC-873: 50_780_000 -> 52_010_000. cells/python was regenerated with 33 adopted upstream samples (TC-866 / TC-872 / TC-874: focused
# programs adapted from the pilot's own examples/ directory) beside its 10 earlier examples: 43 example chunks and 43 gateway 4096-dim example
# vector points (was 10), the generation file grew from 1_923_326 to about 2_080_000 bytes (about 33 KB per 4096-dim example point, plus the
# program text). The committed tree measures 52_001_305 bytes (generation files, pointers and sidecars). Same rule as TC-848..TC-869: the
# measurement rounded up to the next 10_000. The margin under the 55_000_000 lean ceiling is 2_998_695 bytes (2_990_000 from the budget).
# re-pinned by TC-875: 52_010_000 -> 52_880_000. cells/rust, pdf/go and cells/go were regenerated with 20 adopted upstream samples (11, 6 and 3;
# focused programs adapted from their own samples/, _examples/ and examples/ directories) to reach their Appendix C minimums: 6 -> 17, 11 -> 17
# and 12 -> 15 example chunks, each with one gateway 4096-dim example vector point; their three generation files grew by 485_118, 258_580 and
# 131_638 bytes (about 44 KB per example). The committed tree measures 52_876_641 bytes (generation files, pointers and sidecars). Same rule as
# TC-848..TC-873: the measurement rounded up to the next 10_000. The margin under the 55_000_000 lean ceiling is 2_123_359 bytes (2_120_000
# from the budget).
# re-pinned by TC-876: 52_880_000 -> 53_780_000. pdf/net, cells/net, 3d/net, pdf/java and imaging/net were regenerated with 22 adopted upstream
# samples (7, 5, 2, 7 and 1; focused programs adapted from their own docs/*.md code fences, samples/ projects and test suites) to reach their
# Appendix C minimums: 8 -> 15, 13 -> 18, 6 -> 8, 8 -> 15 and 3 -> 4 example chunks, each with one gateway 4096-dim example vector point; their five
# generation files grew by 278_034, 207_817, 81_062, 294_497 and 40_285 bytes (about 41 KB per example). The committed tree measures 53_778_336 bytes
# (generation files, pointers and sidecars). Same rule as TC-848..TC-875: the measurement rounded up to the next 10_000. The margin under the
# 55_000_000 lean ceiling is 1_221_664 bytes (1_220_000 from the budget).
# re-pinned by TC-877: 53_780_000 -> 54_320_000. pdf/typescript, cells/typescript, pdf/cpp and pdf/python were regenerated with 13
# adopted upstream samples (5, 4, 3 and 1; focused programs adapted from their own examples/ directories and, for pdf/python, one
# test) to reach their Appendix C minimums: 7 -> 12, 6 -> 10, 8 -> 11 and 19 -> 20 example chunks, each with one gateway 4096-dim
# example vector point; their four generation files grew by 204_831, 159_917, 128_860 and 39_562 bytes (about 41 KB per example). The
# committed tree measures 54_311_506 bytes (generation files, pointers and sidecars). Same rule as TC-848..TC-876: the measurement
# rounded up to the next 10_000. The margin under the 55_000_000 lean ceiling is 688_494 bytes (680_000 from the budget).
# re-pinned by TC-878: 54_320_000 -> 54_610_000. 3d/java and slides/java were regenerated with 7 adopted upstream samples (6 and 1;
# focused programs adapted from their repositories' own tests) to reach their Appendix C minimums: 4 -> 10 and 13 -> 14 example
# chunks, each with one gateway 4096-dim example vector point; their two generation files grew by 252_680 and 44_784 bytes (about
# 42 KB per example). The committed tree measures 54_608_970 bytes (generation files, pointers and sidecars). Same rule as
# TC-848..TC-877: the measurement rounded up to the next 10_000. The margin under the 55_000_000 lean ceiling is 391_030 bytes
# (390_000 from the budget).
# re-pinned by TC-883: 54_610_000 -> 54_600_000 (downward). 3d/typescript, barcode/python, tex/python and pdf/net were regenerated after the
# extraction fixes: 9 non-exported glTF interfaces are gone and 10 re-exported functions are thin pointers (their three generation files
# shrank by 12_818, 2_509 and 229 bytes), and pdf/net's 123 const members carry a tag (+1_969 bytes). The committed tree measures
# 54_595_383 bytes (generation files, pointers and sidecars). The measurement rounded up to the next 10_000. The margin under the
# 55_000_000 lean ceiling is 404_617 bytes (400_000 from the budget).
# re-pinned by TC-893: 54_600_000 -> 55_850_000. 3d/typescript, cells/typescript, pdf/typescript, cells/rust, pdf/go, cells/cpp and pdf/cpp were
# regenerated with 30 adopted upstream samples (1, 2, 7, 2, 6, 5 and 7; one gateway 4096-dim example vector point each): their seven generation
# files grew by 40_679, 79_015, 278_301, 84_278, 250_029, 215_370 and 299_265 bytes (1_246_937 bytes in total; pdf/typescript also serves 5
# fewer type chunks). The committed tree measures 55_842_320 bytes (generation files, pointers and sidecars). The measurement rounded up to the
# next 10_000. The margin under the 100_000_000 lean ceiling is 44_157_680 bytes (44_150_000 from the budget).
TREE_BYTES_BUDGET = 55_850_000

# The same credential shapes ops/secretscan.py refuses in a commit.
CREDENTIAL_SHAPES: dict[str, re.Pattern[str]] = {
    "github_token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"),
    "github_pat": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "slack_token": re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
}


def chart_pilots() -> list[dict[str, Any]]:
    data = yaml.safe_load(VALUES.read_text(encoding="utf-8"))
    return [dict(p) for p in data["ingestion"]["pilots"]]


def scope_name(pilot: dict[str, Any]) -> str:
    return f"{pilot['family']}__{pilot['platform']}__{pilot['sourceKind']}"


def sidecars(pilot: dict[str, Any]) -> dict[str, str]:
    """label -> file name, from the same helpers the server and the snapshot tool use."""
    return snapshot.sidecar_names(pilot["family"], pilot["platform"])


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def has_registry_sidecar(pilot: dict[str, Any]) -> bool:
    return pilot["platform"] != NO_REGISTRY_PLATFORM


PILOTS = chart_pilots()
PILOT_IDS = [snapshot.pilots.pilot_key(p) for p in PILOTS]


def test_the_chart_names_thirty_two_pilots_and_some_have_no_registry_sidecar() -> None:
    assert len(PILOTS) == EXPECTED_PILOTS
    assert len(set(PILOT_IDS)) == EXPECTED_PILOTS
    # The absence assertions below are only meaningful while at least one pilot is a cpp pilot.
    assert any(not has_registry_sidecar(p) for p in PILOTS)
    assert any(has_registry_sidecar(p) for p in PILOTS)


def test_exactly_the_charts_scope_directories_exist_and_nothing_else_is_a_directory() -> None:
    found = sorted(p.name for p in DEMO_MANIFESTS.iterdir() if p.is_dir())
    assert found == sorted(scope_name(p) for p in PILOTS)
    assert len(found) == EXPECTED_PILOTS


@pytest.mark.parametrize("pilot", PILOTS, ids=PILOT_IDS)
def test_scope_has_its_pointer_one_generation_the_pointer_names_and_real_lexical_content(
    pilot: dict[str, Any],
) -> None:
    scope_dir = DEMO_MANIFESTS / scope_name(pilot)
    generation_id, generation_path = compact.active_generation_path(scope_dir)
    assert sorted(p.name for p in scope_dir.iterdir()) == sorted(
        [compact.ACTIVE_POINTER, generation_path.name]
    )
    generation = read_json(generation_path)
    assert generation["generation_id"] == generation_id
    documents = generation["payload"]["lexical_index"]["documents"]
    assert isinstance(documents, dict) and len(documents) > 0


@pytest.mark.parametrize("pilot", PILOTS, ids=PILOT_IDS)
def test_pilot_has_its_product_reference_and_recent_releases_sidecars_as_valid_json(
    pilot: dict[str, Any],
) -> None:
    names = sidecars(pilot)
    for label in ("product_reference", "recent_releases"):
        path = DEMO_MANIFESTS / names[label]
        assert path.is_file(), names[label]
        # A recent_releases sidecar may legitimately be a two-byte empty document (no releases): only the
        # shape is required, never content.
        read_json(path)


@pytest.mark.parametrize("pilot", PILOTS, ids=PILOT_IDS)
def test_product_reference_names_the_pilot_its_manifest_and_the_pinned_source(pilot: dict[str, Any]) -> None:
    data = read_json(DEMO_MANIFESTS / sidecars(pilot)["product_reference"])
    assert isinstance(data, dict)
    # The PILOT's platform key as the chart names it (net), not the library's own platform value (dotnet).
    assert data["platform"] == pilot["platform"]
    assert isinstance(data["manifest_text"], str)
    if pilot.get("manifestPath"):
        assert data["manifest_text"].strip(), pilot["manifestPath"]
    assert data["source_repository"] == pilot["library"]["repository"]
    assert data["source_ref"] == pilot["library"]["commit"]


@pytest.mark.parametrize("pilot", PILOTS, ids=PILOT_IDS)
def test_package_registry_sidecar_is_required_except_for_cpp_where_it_must_be_absent(
    pilot: dict[str, Any],
) -> None:
    path = DEMO_MANIFESTS / sidecars(pilot)["package_registry"]
    if not has_registry_sidecar(pilot):
        assert not path.exists(), f"{path.name} would claim a verification that never ran"
        return
    assert path.is_file(), path.name
    data = read_json(path)
    assert isinstance(data, dict)
    assert {"verified", "coordinate", "checked_at"} <= set(data), sorted(data)


def test_no_file_outside_the_expected_names_exists_in_the_tree() -> None:
    expected_root = {name for p in PILOTS for label, name in sidecars(p).items() if _expected(p, label)}
    root_files = {p.name for p in DEMO_MANIFESTS.iterdir() if p.is_file()}
    assert root_files == expected_root, (
        sorted(root_files - expected_root),
        sorted(expected_root - root_files),
    )
    for pilot in PILOTS:
        scope_dir = DEMO_MANIFESTS / scope_name(pilot)
        _, generation_path = compact.active_generation_path(scope_dir)
        assert {p.name for p in scope_dir.rglob("*")} == {compact.ACTIVE_POINTER, generation_path.name}


def _expected(pilot: dict[str, Any], label: str) -> bool:
    return label != "package_registry" or has_registry_sidecar(pilot)


def test_no_credential_shaped_value_appears_anywhere_in_the_tree() -> None:
    findings: list[str] = []
    for path in sorted(p for p in DEMO_MANIFESTS.rglob("*") if p.is_file()):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for kind, shape in CREDENTIAL_SHAPES.items():
            if shape.search(text):
                findings.append(f"{path.relative_to(DEMO_MANIFESTS).as_posix()}: {kind}")  # never the value
    assert findings == []


def test_the_whole_tree_is_within_the_size_budget() -> None:
    total = sum(p.stat().st_size for p in DEMO_MANIFESTS.rglob("*") if p.is_file())
    assert total <= TREE_BYTES_BUDGET, (total, TREE_BYTES_BUDGET)


def test_the_tree_budgets_stay_under_the_agreed_lean_ceiling() -> None:
    assert budget_is_within_the_lean_ceiling(TREE_BYTES_BUDGET), (TREE_BYTES_BUDGET, LEAN_CEILING_BYTES)
