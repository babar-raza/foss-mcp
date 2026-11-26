"""G3/TC-346: scripts/release/compact_demo_manifests.py and the lean committed infra/demo-manifests/ tree.

Offline: no docker, no network, no embedding call. Part (a)-(c) exercise the tool on synthetic scopes in
tmp_path; part (d) pins the REAL committed tree - its size budget, and that every scope still loads
through the real GenerationManifestStore and still carries real, non-empty lexical content.
"""

from __future__ import annotations

import importlib
import json
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
TOOL = RELEASE_DIR / "compact_demo_manifests.py"
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"

sys.path.insert(0, str(RELEASE_DIR))

import compact_demo_manifests as compact  # noqa: E402

from foss_mcp.indexing.generation_manifest import GenerationManifestStore, build_manifest  # noqa: E402
from foss_mcp.indexing.vector_index_writer import EXAMPLE_MARKER  # noqa: E402

# Measured after compaction on the committed tree (TC-346): 40 scopes, total 17,505,012 bytes (16.7 MiB),
# median generation file 209,084 bytes, largest 2,344,171 bytes (before: 967.6 MiB, up to 45 MB per file).
# Each bound carries about 25% headroom over its measurement.
# re-pinned by TC-551: 40 -> 32
EXPECTED_SCOPES = 32
# Re-pinned 2026-10-14 (TC-503, rev-b487453): the final re-ingest grew the tree to 28_069_555 bytes total, median 577_817, largest 2_944_920
# (the largest-file budget above still holds), because of complete API extraction plus quantised vectors for verified-example chunks.
# Re-measured 2026-10-17 on the supervisor data commit 58ba5861 (cluster re-ingest of all 32 pilots on rev-e4a6ada): tree 41,687,973 bytes over 32 scopes,
# median generation file 762,806, largest 5,098,150 (pdf/java), then pdf/typescript 4,767,300, pdf/net 3,430,234, html/python 3,052,169.
# The tree grew because thirteen pilots now hold their WHOLE public surface (pdf/java 1,239 types, pdf/typescript 1,333 types and 3,060
# functions, pdf/net 901 types) instead of a 300-type cap. Each budget is the measurement x 1.05 rounded up to the next 10,000.
# Re-measured 2026-10-21 (TC-536) on the committed tree after the supervisor's final re-ingest of all 32 pilots
# (commit ad8c2329, image revision rev-9993ea85, Round 3 cards TC-557 to TC-566): total 41_732_902 bytes over 32
# generation files, largest 5_771_402 (html/python, up from pdf/java), median 763_382.5, smallest 91_465. The tree
# grew because Round 3 renders per-member documentation text (capped at 300 characters per member by TC-527) for
# every pilot, not only the 13 pilots TC-553 already measured. Each budget is the measurement x 1.05 rounded up to
# the next 10,000, same rule as TC-503 and TC-553.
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
# re-pinned by TC-869: 50_690_000 -> 50_780_000. The final re-measure: all 32 baked pilots are 4096-dim (no 64-dim hashing index is left),
# the committed tree measures 50_680_690 bytes (generation files, pointers and sidecars). The measurement rounded up to the next 10_000 is
# 50_690_000, which leaves 9_310 bytes, too little for even one more authored example (about 33 KB per 4096-dim example point), so the
# final budget keeps about 100 KB of headroom for the next regeneration: 50_780_000, 99_310 bytes above the measured tree and 4_220_000
# below the 55_000_000 lean ceiling (the usual x 1.05 would be 53_214_725, which would leave the budget loose by 2.5 MB).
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
# re-pinned by TC-778: 6_060_000 -> 7_390_000 (the largest generation file is pdf/java again, now
# 7_031_594 bytes, after the supervisor's TC-743/TC-744/TC-748 authored-examples re-ingest finally
# caught pdf/java's own generation up to the per-member documentation rendering already present on
# every other pilot since TC-536: 1,097 of its 1,239 symbol chunks grew, none shrank, while the
# symbol/doc/example chunk COUNTS stayed exactly 1,239/20 before growing to 7 examples - confirmed
# real content, not duplication (stats.duplicate_chunk_ids stays 0). 7_031_594 x 1.05 = 7_383_173.7,
# rounded up to the next 10_000, same rule as TC-503/553/536.
# re-pinned by TC-876: 7_390_000 -> 7_630_000. pdf/java (the largest generation file) was regenerated with 7 adopted upstream samples (8 -> 15
# example chunks, 7 more 4096-dim vector points): it measures 7_629_116 bytes. The measurement rounded up to the next 10_000 (a re-pin only
# upward, never the usual x 1.05).
LARGEST_FILE_BYTES_BUDGET = 7_630_000
# re-pinned by TC-536: 810_000 -> 810_000 (median re-measured at 763_382.5 bytes; 763_382.5 x 1.05 = 801_551.6,
# which still rounds up to 810_000, so the pinned number does not move)
# re-pinned by TC-849: 810_000 -> 890_000. Cohort C2's regenerated pilots carry 4096-dim example vectors, which moved the median
# generation file (over the 32 scopes) to 844_338.5 bytes; 844_338.5 x 1.05 = 886_555.4, rounded up to the next 10_000.
# re-pinned by TC-850: 890_000 -> 990_000. Cohort C3's regenerated Java pilots carry 4096-dim example vectors, which moved the median
# generation file (over the 32 scopes) to 934_366 bytes; 934_366 x 1.05 = 981_084.3, rounded up to the next 10_000.
# re-pinned by TC-851: 990_000 -> 1_050_000. Cohort C4's regenerated TypeScript pilots carry 4096-dim example vectors, which moved the median
# generation file (over the 32 scopes) to 998_887 bytes; 998_887 x 1.05 = 1_048_831.4, rounded up to the next 10_000.
# re-pinned by TC-852: 1_050_000 -> 1_140_000. Cohort C5's regenerated pilots carry 4096-dim example vectors (all 32 pilots do now), which moved
# the median generation file (over the 32 scopes) to 1_078_914 bytes; 1_078_914 x 1.05 = 1_132_859.7, rounded up to the next 10_000.
# re-pinned by TC-869: 1_140_000 -> 1_090_000. Final re-measure of the median generation file (over the 32 scopes, all 4096-dim): 1_078_914
# bytes. The old budget was the TC-852 measurement x 1.05, which left 61_086 bytes of slack; the measurement rounded up to the next
# 10_000 is 1_080_000 (1_086 bytes of slack), and one more 10_000 step (1_090_000, 11_086 bytes) is kept for a small regeneration.
# re-pinned by TC-873: 1_090_000 -> 1_220_000. cells/python was regenerated with 33 adopted upstream samples (10 -> 43 examples, 43 gateway
# 4096-dim vector points): its generation file grew from 1_923_326 to about 2_080_000 bytes, which moved it from below to above the middle of
# the 32 scopes, so the median generation file (over the 32 scopes) is now 1_214_625 bytes. The measurement rounded up to the next 10_000
# (a re-pin only upward, never the usual x 1.05).
# re-pinned by TC-875: 1_220_000 -> 1_240_000. cells/rust, pdf/go and cells/go were regenerated with 20 adopted upstream samples, which moved
# the middle of the 32 scopes up: the median generation file (over the 32 scopes) is now 1_235_879 bytes. The measurement rounded up to the next
# 10_000 (a re-pin only upward).
# re-pinned by TC-877: 1_240_000 -> 1_340_000. The pdf/typescript generation file grew from 1_215_025 to 1_419_856 bytes with its 5
# adopted samples, moving it from below to above the middle of the 32 scopes: the median generation file (over the 32 scopes) is now
# 1_338_294.5 bytes. The measurement rounded up to the next 10_000 (a re-pin only upward).
# re-pinned by TC-893: 1_340_000 -> 1_400_000. The adopted samples moved the middle of the 32 scopes up (cells/rust is now 1_341_011 bytes and
# words/python 1_451_663 bytes sit in the middle): the median generation file (over the 32 scopes) is now 1_396_337 bytes. The measurement
# rounded up to the next 10_000 (a re-pin only upward).
MEDIAN_FILE_BYTES_BUDGET = 1_400_000
# The lean standalone image was agreed with the operator at 45 MB for the baked tree. Raised to 55 MB by TC-854 on 2026-11-14,
# recorded as OQ-029 (PROVISIONAL_ACCEPT, decided by the supervisor under the standing directive), and to 100 MB by the operator
# on 2026-11-26 (interactive answer '100 MB', recorded by TC-893 in docs/DECISION_LOG.md).
# Why: gateway-dimension (4096) example vectors make find_examples hybrid instead of permanently lexical-only, at about 33 KB per
# example point; the committed tree is 44.46 MB after cohort C1 and about 49.7 MB once the ~21 remaining pilots are regenerated.
# Quantising the vectors and changing their on-disk encoding were rejected (see docs/DECISION_LOG.md). A worker never moves it
# without such a recorded decision.
LEAN_CEILING_BYTES = 100_000_000
# Added by TC-778 as {64, 4096}, tightened to {4096} by TC-869. While the pilots were being regenerated the committed tree
# legitimately served TWO vector dimensions: the local offline hashing fallback's 64
# (src/foss_mcp/indexing/hashing_embedding_provider.py, `dimension: int = 64`) and the real gateway's 4096
# (gateway_embedding_provider.py, `_DEFAULT_DIMENSION = 4096`). Cohorts C0 to C5 and the tex/python and imaging/net
# re-pins (TC-848..TC-853, TC-868) have since moved every one of the 32 baked pilots to gateway vectors, and a 64-dim
# hashing index makes find_examples permanently lexical-only, so a 64 is now a regression, not a legitimate dimension.
# What must hold for every pilot is that its declared dimension is 4096 and that each kept point's own vector length
# matches its OWN generation's declared dimension - asserted in test_real_tree_every_kept_vector_point_is_an_example_chunk_and_keeps_its_fields.
LEGITIMATE_VECTOR_DIMENSIONS = {4096}


def budget_is_within_the_lean_ceiling(budget: int, ceiling: int = LEAN_CEILING_BYTES) -> bool:
    """True when a tree-size budget does not exceed the operator-agreed lean ceiling."""
    return budget <= ceiling


FAMILY, PLATFORM, SOURCE_KIND = "pdf", "go", "self_extracted"
SCOPE_DIR_NAME = f"{FAMILY}__{PLATFORM}__{SOURCE_KIND}"
SCOPE = f"{FAMILY}::{PLATFORM}::{SOURCE_KIND}"


def _point(generation_id: str, n: int, text: str, **extra: Any) -> dict[str, Any]:
    return {
        "chunk_id": f"chunk{n}",
        "point_id": f"{generation_id}::point::chunk{n}",
        "text": text,
        "vector": [0.1 * n, -0.25, 1.0 / 3.0, 2.5e-07],
        **extra,
    }


def _payload(generation_id: str) -> dict[str, Any]:
    return {
        "lexical_index": {
            "doc_freq": {"alpha": 2, "café": 1},
            "documents": {
                "chunk0": {"tf": {"alpha": 1}, "length": 3},
                "chunk1": {"tf": {"alpha": 1, "café": 1}, "length": 5},
            },
            "generation_id": generation_id,
        },
        "vector_index": {
            "dimension": 4,
            "generation_id": generation_id,
            "points": [
                _point(generation_id, 0, "plain prose with no sample block"),
                _point(generation_id, 1, f"{EXAMPLE_MARKER} café ✓ code()", rank=7),
                _point(generation_id, 2, "reference text, nothing special"),
                _point(generation_id, 3, f"intro\n{EXAMPLE_MARKER}\n  run()"),
                _point(generation_id, 4, "another plain chunk"),
            ],
        },
    }


def make_scope(root: Path, name: str = SCOPE_DIR_NAME) -> tuple[Path, str, str]:
    """Write a scope with TWO generations through the real store; the newer one is active.

    Returns (scope_dir, old_generation_id, active_generation_id)."""
    family, platform, source_kind = name.split("__")
    store = GenerationManifestStore(root)
    ids = []
    for version in ("20260101T000000000000Z-aaaa1111", "20260202T000000000000Z-bbbb2222"):
        generation_id = build_manifest(family, platform, source_kind, version).generation_id
        manifest = build_manifest(family, platform, source_kind, version, _payload(generation_id))
        store.write_generation(manifest)
        ids.append(manifest.generation_id)
    scope_dir = root / name
    (scope_dir / "active_pointer.json").write_text(json.dumps({"generation_id": ids[1]}), encoding="utf-8")
    return scope_dir, ids[0], ids[1]


def generation_files(scope_dir: Path) -> list[Path]:
    return sorted(scope_dir.glob("generation__*.json"))


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def real_scope_dirs() -> list[Path]:
    return sorted(p for p in DEMO_MANIFESTS.iterdir() if p.is_dir())


def real_generation_file(scope_dir: Path) -> Path:
    files = generation_files(scope_dir)
    assert len(files) == 1, (scope_dir.name, [f.name for f in files])
    return files[0]


# ---------------------------------------------------------------------------------------------------
# (a) synthetic scope: what compaction keeps, drops and preserves
# ---------------------------------------------------------------------------------------------------


def test_only_the_active_generation_remains(tmp_path: Path) -> None:
    scope_dir, old_id, active_id = make_scope(tmp_path)
    assert len(generation_files(scope_dir)) == 2

    assert compact.main(["--root", str(tmp_path)]) == 0

    remaining = generation_files(scope_dir)
    assert [p.name for p in remaining] == [f"generation__{active_id.rsplit('::', 1)[-1]}.json"]
    assert old_id.rsplit("::", 1)[-1] not in remaining[0].name
    assert json.loads((scope_dir / "active_pointer.json").read_text(encoding="utf-8")) == {
        "generation_id": active_id
    }


def test_only_example_points_remain_with_every_field_intact(tmp_path: Path) -> None:
    scope_dir, _, active_id = make_scope(tmp_path)
    before = _payload(active_id)["vector_index"]["points"]

    assert compact.main(["--root", str(tmp_path)]) == 0

    doc = json.loads(generation_files(scope_dir)[0].read_text(encoding="utf-8"))
    vector_index = doc["payload"]["vector_index"]
    assert vector_index["points"] == [before[1], before[3]]  # order kept, every field kept (incl. "rank")
    assert all(EXAMPLE_MARKER in p["text"] for p in vector_index["points"])
    assert vector_index["points"][0]["rank"] == 7
    assert vector_index["dimension"] == 4
    assert vector_index["generation_id"] == active_id


def test_lexical_index_is_equal_and_the_file_is_compact_sorted_utf8_json(tmp_path: Path) -> None:
    scope_dir, _, active_id = make_scope(tmp_path)

    assert compact.main(["--root", str(tmp_path)]) == 0

    path = generation_files(scope_dir)[0]
    raw = path.read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    assert doc["payload"]["lexical_index"] == _payload(active_id)["lexical_index"]
    assert raw.endswith(b"}\n") and not raw.endswith(b"\n\n")
    assert raw == (json.dumps(doc, separators=(",", ":"), sort_keys=True, ensure_ascii=False) + "\n").encode()
    assert b"\n" not in raw[:-1]  # one line: no indentation (separator padding is ruled out by the equality)
    assert "café".encode() in raw  # genuine UTF-8, not \u escapes
    assert list(doc) == sorted(doc)


def test_compacted_scope_still_loads_through_the_real_store(tmp_path: Path) -> None:
    scope_dir, _, active_id = make_scope(tmp_path)
    assert compact.main(["--root", str(tmp_path)]) == 0

    store = GenerationManifestStore(tmp_path)
    assert store.read_active(SCOPE) == active_id
    manifest = store.read_generation(SCOPE, active_id)
    assert manifest.generation_id == active_id
    assert manifest.payload["lexical_index"]["documents"]
    assert sorted(p.name for p in scope_dir.iterdir()) == sorted(
        ["active_pointer.json", generation_files(scope_dir)[0].name]
    )


def test_a_second_run_is_a_noop_with_identical_bytes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_scope(tmp_path)
    assert compact.main(["--root", str(tmp_path)]) == 0
    first = snapshot(tmp_path)
    capsys.readouterr()

    assert compact.main(["--root", str(tmp_path)]) == 0

    assert snapshot(tmp_path) == first
    assert "0 scope(s) compact" in capsys.readouterr().out  # nothing was left to change
    assert compact.main(["--root", str(tmp_path), "--check"]) == 0


def test_the_report_has_one_line_per_scope_and_a_total(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_scope(tmp_path)
    make_scope(tmp_path, "pdf__java__self_extracted")

    assert compact.main(["--root", str(tmp_path)]) == 0

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("pdf__go__self_extracted:") and "kept 2 dropped 3" in lines[0]
    assert lines[1].startswith("pdf__java__self_extracted:")
    assert lines[2].startswith("total: 2 scopes,") and "kept 4 dropped 6" in lines[2]


# ---------------------------------------------------------------------------------------------------
# (b) a pointer naming a missing generation
# ---------------------------------------------------------------------------------------------------


def test_a_pointer_naming_a_missing_generation_exits_2_naming_the_scope_and_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_scope(tmp_path, "pdf__java__self_extracted")
    broken, _, _ = make_scope(tmp_path)
    (broken / "active_pointer.json").write_text(
        json.dumps({"generation_id": f"{SCOPE}::20991231T000000000000Z-ffffffff"}), encoding="utf-8"
    )
    before = snapshot(tmp_path)

    assert compact.main(["--root", str(tmp_path)]) == 2

    assert SCOPE_DIR_NAME in capsys.readouterr().err
    assert snapshot(tmp_path) == before  # the healthy sibling was not touched either


def test_a_scope_without_an_active_pointer_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scope_dir, _, _ = make_scope(tmp_path)
    (scope_dir / "active_pointer.json").unlink()

    assert compact.main(["--root", str(tmp_path)]) == 2
    assert SCOPE_DIR_NAME in capsys.readouterr().err
    assert len(generation_files(scope_dir)) == 2


# ---------------------------------------------------------------------------------------------------
# (c) --check and --dry-run
# ---------------------------------------------------------------------------------------------------


def test_check_exits_1_on_a_non_compact_scope_and_0_after_compaction_and_changes_nothing(
    tmp_path: Path,
) -> None:
    make_scope(tmp_path)
    before = snapshot(tmp_path)

    assert compact.main(["--root", str(tmp_path), "--check"]) == 1
    assert snapshot(tmp_path) == before

    assert compact.main(["--root", str(tmp_path)]) == 0
    after = snapshot(tmp_path)
    assert after != before

    assert compact.main(["--root", str(tmp_path), "--check"]) == 0
    assert snapshot(tmp_path) == after


def test_a_scope_with_a_stale_generation_file_alone_is_not_compact(tmp_path: Path) -> None:
    scope_dir, old_id, _ = make_scope(tmp_path)
    assert compact.main(["--root", str(tmp_path)]) == 0
    stale = scope_dir / f"generation__{old_id.rsplit('::', 1)[-1]}.json"
    stale.write_text("{}", encoding="utf-8")

    assert compact.main(["--root", str(tmp_path), "--check"]) == 1
    assert compact.main(["--root", str(tmp_path)]) == 0
    assert not stale.exists()


def test_dry_run_reports_but_changes_nothing_and_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_scope(tmp_path)
    before = snapshot(tmp_path)

    assert compact.main(["--root", str(tmp_path), "--dry-run"]) == 0

    assert snapshot(tmp_path) == before
    assert "kept 2 dropped 3" in capsys.readouterr().out


def test_the_tool_runs_as_a_standalone_script_and_imports_the_marker_instead_of_copying_it(
    tmp_path: Path,
) -> None:
    make_scope(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--root", str(tmp_path), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=120,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "total: 1 scopes" in proc.stdout

    source = TOOL.read_text(encoding="utf-8")
    assert "from foss_mcp.indexing.vector_index_writer import EXAMPLE_MARKER" in source
    assert 'EXAMPLE_MARKER = "' not in source
    assert compact.EXAMPLE_MARKER is EXAMPLE_MARKER


# ---------------------------------------------------------------------------------------------------
# (d) the REAL committed tree
# ---------------------------------------------------------------------------------------------------


def test_real_tree_has_thirty_two_scopes_each_with_one_generation_file_and_its_pointer() -> None:
    scopes = real_scope_dirs()
    assert len(scopes) == EXPECTED_SCOPES
    for scope_dir in scopes:
        generation_file = real_generation_file(scope_dir)
        assert sorted(p.name for p in scope_dir.iterdir()) == sorted(
            ["active_pointer.json", generation_file.name]
        ), scope_dir.name


def test_real_tree_is_within_the_lean_budget() -> None:
    sizes = [real_generation_file(d).stat().st_size for d in real_scope_dirs()]
    total = sum(p.stat().st_size for p in DEMO_MANIFESTS.rglob("*") if p.is_file())

    assert total <= TREE_BYTES_BUDGET, (total, TREE_BYTES_BUDGET)
    assert max(sizes) <= LARGEST_FILE_BYTES_BUDGET, (max(sizes), LARGEST_FILE_BYTES_BUDGET)
    assert statistics.median(sizes) <= MEDIAN_FILE_BYTES_BUDGET, (
        statistics.median(sizes),
        MEDIAN_FILE_BYTES_BUDGET,
    )


def test_the_tree_budgets_stay_under_the_agreed_lean_ceiling() -> None:
    # lazy: the sidecars test module imports this one
    sidecars_test = importlib.import_module("tests.deploy.test_demo_manifests_sidecars")

    assert budget_is_within_the_lean_ceiling(TREE_BYTES_BUDGET), (TREE_BYTES_BUDGET, LEAN_CEILING_BYTES)
    assert budget_is_within_the_lean_ceiling(sidecars_test.TREE_BYTES_BUDGET), (
        sidecars_test.TREE_BYTES_BUDGET,
        LEAN_CEILING_BYTES,
    )
    assert LEAN_CEILING_BYTES == 100_000_000


def test_the_ceiling_helper_rejects_a_budget_above_the_ceiling() -> None:
    assert budget_is_within_the_lean_ceiling(100_000_000)
    assert not budget_is_within_the_lean_ceiling(100_000_001)
    assert budget_is_within_the_lean_ceiling(55_000_001)
    assert not budget_is_within_the_lean_ceiling(105_000_000)
    assert budget_is_within_the_lean_ceiling(1_000, ceiling=1_000)
    assert not budget_is_within_the_lean_ceiling(1_001, ceiling=1_000)


def test_release_md_names_the_lean_ceiling_and_this_test_file() -> None:
    text = " ".join((REPO_ROOT / "docs" / "RELEASE.md").read_text(encoding="utf-8").split())
    assert "100 MB" in text
    assert "test_compact_demo_manifests.py" in text


def test_real_tree_check_exits_0_so_the_committed_tree_is_already_compact(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert compact.main(["--root", str(DEMO_MANIFESTS), "--check"]) == 0
    assert "0 scope(s) compact" in capsys.readouterr().out


def test_real_tree_every_scope_loads_through_the_store_with_real_non_empty_lexical_content() -> None:
    store = GenerationManifestStore(DEMO_MANIFESTS)
    for scope_dir in real_scope_dirs():
        scope = scope_dir.name.replace("__", "::")
        active_id = store.read_active(scope)
        assert active_id, scope_dir.name
        manifest = store.read_generation(scope, active_id)
        assert manifest.generation_id == active_id
        lexical = manifest.payload["lexical_index"]
        assert isinstance(lexical["documents"], dict) and len(lexical["documents"]) > 0, scope_dir.name
        assert isinstance(lexical["doc_freq"], dict) and len(lexical["doc_freq"]) > 0, scope_dir.name
        assert any(doc for doc in lexical["documents"].values()), scope_dir.name


def test_real_tree_every_kept_vector_point_is_an_example_chunk_and_keeps_its_fields() -> None:
    kept_total = 0
    for scope_dir in real_scope_dirs():
        doc = json.loads(real_generation_file(scope_dir).read_text(encoding="utf-8"))
        vector_index = doc["payload"]["vector_index"]
        assert vector_index["generation_id"] == doc["generation_id"], scope_dir.name
        assert vector_index["dimension"] in LEGITIMATE_VECTOR_DIMENSIONS, scope_dir.name
        for point in vector_index["points"]:
            assert EXAMPLE_MARKER in point["text"], (scope_dir.name, point["point_id"])
            assert sorted(point) == ["chunk_id", "point_id", "text", "vector"], scope_dir.name
            assert len(point["vector"]) == vector_index["dimension"], (scope_dir.name, point["point_id"])
        kept_total += len(vector_index["points"])
    assert kept_total > 0  # the pdf/go-style example chunks really survived
