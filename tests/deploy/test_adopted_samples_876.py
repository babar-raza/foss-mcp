"""G3/TC-876: pdf/net, cells/net, 3d/net, pdf/java and imaging/net serve upstream samples adopted from their own
repositories (REQ-G3-014).

Appendix C sets a minimum number of served, verified examples per pilot: pdf/net 15, cells/net 18, 3d/net 8,
pdf/java 15, imaging/net 4. Before this card they served 8, 13, 6, 8 and 3, so the group was 22 examples short.
TC-872 added the ``kind: upstream-sample`` entry of the authored sidecar and TC-874 the serving of it; this card
adopted exactly 22 focused programs, one capability each, and regenerated only these five pilots. The material is the
``samples/`` projects of cells/net, the test suites of 3d/net and imaging/net, and the code fences of the ``docs/*.md``
pages of pdf/net and pdf/java (which ship no sample directory). This test pins, offline from the committed files only,
per pilot:

* the served example count meets the pilot's minimum (or, when an adopted sample is honestly lost, the measured
  shortfall is pinned in the pilot's own pin, ``measured_shortfall``, with its reason; none is);
* every example served before this card is still served;
* the sidecar holds the adopted entries, each with a ``source`` block naming the upstream file it was adapted from and
  the pilot's pinned commit, the MIT licence and a stated adaptation, and a title of at most 12 words;
* every example chunk carries ``Verification-Level:`` and ``Verified-With:`` lines and holds exactly one example;
* every example chunk has a 4096-dim vector point;
* every adopted entry is published (honest publish, TC-802: a sample whose run failed or printed nothing is not)
  with the upstream-sample provenance, ran and produced output, carries a ``Sample-Source:`` line naming its file and
  the commit, and the verification cache holds a passing verdict for it.

TC-903: the count and source-path pins below are this card's own entries; every other check here covers samples a
later card adopts too. Those (title -> file), a retitle of an example served before (old -> new), an honest loss
(``unpublished_samples``: title -> reason) and a measured shortfall are the pilot's own pin, so a data card edits
only its pilot's file.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

import infra.build_chunks as build_chunks
from foss_mcp.indexing.example_candidates import CandidateExample, normalised_code_sha256
from tests.conformance import pilot_pins

REPO_ROOT = Path(__file__).resolve().parents[2]
VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"
GATEWAY_DIMENSION = 4096
# The group's measured shortfall before this card (22) plus the one spare example the card allows.
GROUP_ADOPTION_CAP = 23
_EXAMPLE_FQN_LINE = re.compile(r"^FQN: Example: ", re.MULTILINE)


@dataclass(frozen=True)
class Pilot:
    key: str  # <family>_<platform>
    scope: str  # infra/demo-manifests/<scope>
    minimum: int  # Appendix C minimum of served examples
    adopted: int  # upstream-sample entries this card adopted
    source_path: re.Pattern[str]  # the upstream path an adopted entry may name
    served_before: tuple[str, ...]  # the example titles served before this card


PILOTS = (
    Pilot(
        "pdf_net",
        "pdf__net__self_extracted",
        15,
        7,
        re.compile(r"docs/[a-z-]+\.md"),
        (
            "Add a Watermark Annotation",
            "Installation, Dependencies, and Quick Start",
            "Extract Text Fragments from a Saved Page",
            "Build Visible and Hidden Optional-Content Layers and Confirm Them After a Reload",
            "Add an AcroForm text box field, fill it, confirm value after reload",
            "Encrypt a document and reject the wrong password on reopen",
            "Build a nested bookmark hierarchy and confirm it after a reload",
            "Embed files with a description and MIME type, look up by name",
        ),
    ),
    Pilot(
        "cells_net",
        "cells__net__self_extracted",
        18,
        5,
        re.compile(r"samples/Aspose\.Cells_FOSS\.Samples\.[A-Za-z]+/Program\.cs"),
        (
            "Load a workbook with recovery diagnostics",
            "Export a worksheet to PDF",
            "Quick Start",
            "Embed Pictures Anchored to Specific Cells",
            "Restrict edits, resize layout dimensions, and combine a header block",
            "Highlight Data With Conditional Formatting",
            "Validate Cell Input",
            "Draw Auto Shapes Anchored to Specific Cells",
            "Add Hyperlinks and Named Ranges",
            "Store Document Metadata in the Core and Extended Property Groups",
            "Attach Legacy Comments to Specific Cells",
            "Build a Table With Totals",
            "Convert XLSX to PDF",
        ),
    ),
    Pilot(
        "3d_net",
        "3d__net__self_extracted",
        8,
        2,
        re.compile(r"src/test/Aspose\.ThreeD\.Tests/(?:[a-z]+/)?[A-Za-z]+\.cs"),
        (
            "Save a Box Mesh as an STL File",
            "Save a Scene as glTF and Count Its Nodes and Meshes",
            "Save a Cylinder Mesh as STL and Reload Its Polygon Count",
            "Recursively Count Every Descendant Node Across a Multi-Level Child Hierarchy",
            "Round-Trip a Multi-Entity Scene Through Microsoft 3MF",
            "Compose a Scale-Then-Translate Transform with TransformBuilder",
        ),
    ),
    Pilot(
        "pdf_java",
        "pdf__java__self_extracted",
        15,
        7,
        re.compile(r"docs/[a-z-]+\.md"),
        (
            "Build an AcroForm radio group and verify its selection after reload",
            "Render a PDF to a PNG raster and verify its byte signature",
            "Fill an AcroForm text field and read its value after reload",
            "Build a two-column row and confirm its text survives a reload",
            "Create a Document with Widget Annotation",
            "Confirm a Paragraph Survives a Save and Reload via TextAbsorber",
            "Inspect Document Page Dimensions",
            "Set document title and author and read them back after a reload",
        ),
    ),
    Pilot(
        "imaging_net",
        "imaging__net__self_extracted",
        4,
        1,
        re.compile(r"tests/Aspose\.Imaging\.Foss\.Tests/[A-Za-z]+\.cs"),
        (
            "Read the size of a one-pixel BMP file",
            "Probe a PNG stream asynchronously",
            "Detect an image format from PNG signature bytes",
        ),
    ),
)
PILOTS_BY_KEY = {pilot.key: pilot for pilot in PILOTS}

# Test-suite scaffolding and external inputs an adapted standalone program must not carry.
_SCAFFOLDING = (
    "Assert.",
    "[Fact]",
    "[Theory]",
    "@Test",
    "assertEquals(",
    "testdata",
    "input.pdf",
    "sample.pdf",
    "Console.ReadLine",
)


def _library(pilot: Pilot) -> dict[str, Any]:
    values = yaml.safe_load(VALUES.read_text(encoding="utf-8"))
    for entry in values["ingestion"]["pilots"]:
        if f"{entry['family']}_{entry['platform']}" == pilot.key:
            return dict(entry["library"])
    raise AssertionError(f"{pilot.key} is not a pilot in values.yaml")


def _pinned_commit(pilot: Pilot) -> str:
    return str(_library(pilot)["commit"])


def _verification_cache_key(pilot: Pilot, sample: dict[str, Any]) -> str:
    """The ``code_sha256`` the ingestion keys a sidecar program's verdict on (``build_chunks._cache_key_text``): the
    program itself for dotnet; the program plus its own import lines for java, whose assembly needs the built jar."""
    code = sample["code"].strip()
    candidate = CandidateExample(
        title=sample["title"],
        description=sample["description"],
        language=_sidecar(pilot)["language"],
        code=code,
        page_code=(code,),
        code_sha256=sample["code_sha256"],
    )
    return normalised_code_sha256(build_chunks._cache_key_text(candidate, code, _library(pilot)["platform"]))


def _sidecar(pilot: Pilot) -> dict[str, Any]:
    path = REPO_ROOT / "tests" / "fixtures" / "furnished" / pilot.key / "authored_examples.yaml"
    return yaml.safe_load(path.read_bytes().decode("utf-8"))


def _samples(pilot: Pilot) -> list[dict[str, Any]]:
    return [example for example in _sidecar(pilot)["examples"] if example.get("kind") == "upstream-sample"]


def _later_samples(pilot: Pilot) -> dict[str, str]:
    """title -> upstream file of the samples adopted into *pilot* after this card (the pilot's pin)."""
    return dict(pilot_pins.pin(pilot.key).get("later_samples", {}))


def _own_samples(pilot: Pilot) -> list[dict[str, Any]]:
    """The samples this card adopted."""
    return [sample for sample in _samples(pilot) if sample["title"] not in _later_samples(pilot)]


def _retitled(pilot: Pilot) -> dict[str, str]:
    """old title -> new title of the examples served before this card that were retitled (the pilot's pin)."""
    return dict(pilot_pins.pin(pilot.key).get("retitled_examples", {}))


def _unpublished(pilot: Pilot) -> dict[str, str]:
    """Honest publish (TC-802): an adopted sample whose run failed or printed nothing is not published. title ->
    reason, from the pilot's pin; none was lost when this card regenerated the pilots."""
    return dict(pilot_pins.pin(pilot.key).get("unpublished_samples", {}))


def _generation(pilot: Pilot) -> dict[str, Any]:
    scope = REPO_ROOT / "infra" / "demo-manifests" / pilot.scope
    pointer = json.loads((scope / "active_pointer.json").read_text(encoding="utf-8"))
    version = pointer["generation_id"].rsplit("::", 1)[-1]
    return json.loads((scope / f"generation__{version}.json").read_text(encoding="utf-8"))


def _example_chunks(pilot: Pilot) -> dict[str, str]:
    documents = _generation(pilot)["payload"]["lexical_index"]["documents"]
    return {
        chunk_id: str(chunk.get("text", ""))
        for chunk_id, chunk in documents.items()
        if _EXAMPLE_FQN_LINE.search(str(chunk.get("text", "")))
    }


def _chunk_titled(pilot: Pilot, title: str) -> str | None:
    for text in _example_chunks(pilot).values():
        if text.startswith(f"FQN: Example: {title}\n"):
            return text
    return None


def test_the_group_adopts_no_more_than_its_measured_shortfall_plus_one_example() -> None:
    shortfall = sum(pilot.minimum - len(pilot.served_before) for pilot in PILOTS)
    adopted = sum(len(_own_samples(pilot)) for pilot in PILOTS)
    assert shortfall + 1 == GROUP_ADOPTION_CAP
    assert adopted <= GROUP_ADOPTION_CAP, adopted


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_the_pilot_serves_its_appendix_c_minimum_or_pins_the_measured_shortfall(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    served = len(_example_chunks(pilot))
    assert _generation(pilot)["payload"]["stats"]["examples"] == served
    measured_shortfall = pilot_pins.pin(key).get("measured_shortfall")
    if measured_shortfall is not None:
        shortfall, reason = measured_shortfall["examples"], measured_shortfall["reason"]
        assert shortfall > 0 and reason.strip()
        assert served == pilot.minimum - shortfall, (key, served)
    else:
        assert served >= pilot.minimum, (key, served, pilot.minimum)


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_every_example_served_before_this_card_is_still_served(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    retitled = _retitled(pilot)
    assert set(retitled) <= set(pilot.served_before), sorted(set(retitled) - set(pilot.served_before))
    removed = [
        title for title in pilot.served_before if _chunk_titled(pilot, retitled.get(title, title)) is None
    ]
    assert not removed, removed


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_the_sidecar_adopts_the_samples_with_a_source_block_at_the_pinned_commit(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    commit = _pinned_commit(pilot)
    assert _sidecar(pilot)["library_commit"] == commit
    samples = _samples(pilot)
    later = _later_samples(pilot)
    assert len(_own_samples(pilot)) == pilot.adopted
    assert set(later) <= {sample["title"] for sample in samples}
    for sample in samples:
        source = sample["source"]
        assert set(source) == {"path", "commit", "license", "adaptation"}, sample["title"]
        assert source["commit"] == commit, sample["title"]
        assert source["license"] == "MIT", sample["title"]
        if sample["title"] in later:
            assert source["path"] == later[sample["title"]], (sample["title"], source["path"])
        else:
            assert pilot.source_path.fullmatch(source["path"]), (sample["title"], source["path"])
        assert source["adaptation"].strip(), sample["title"]


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_the_adopted_titles_are_short_distinct_and_the_code_is_distinct_and_standalone(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    examples = _sidecar(pilot)["examples"]
    titles = [example["title"].lower() for example in examples]
    assert len(set(titles)) == len(titles)
    for title in titles:
        assert len(title.split()) <= 12, title
    before = {title.lower() for title in pilot.served_before}
    authored = {example["title"].lower() for example in examples if example.get("kind") != "upstream-sample"}
    for sample in _samples(pilot):
        assert sample["title"].lower() not in (before | authored), sample["title"]
        for word in _SCAFFOLDING:
            assert word not in sample["code"], (sample["title"], word)
    codes = [re.sub(r"\s+", " ", example["code"]).strip() for example in examples]
    assert len(set(codes)) == len(codes), "two entries carry the same program"


def test_the_adopted_titles_are_distinct_across_the_group() -> None:
    titles = [sample["title"].lower() for pilot in PILOTS for sample in _samples(pilot)]
    assert len(set(titles)) == len(titles)


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_every_adopted_program_prints_its_result(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    for sample in _samples(pilot):
        assert re.search(r"\bConsole\.WriteLine\(|\bSystem\.out\.println\(", sample["code"]), sample["title"]


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_every_example_chunk_is_verified_and_holds_one_example(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    chunks = _example_chunks(pilot)
    assert chunks
    for chunk_id, text in chunks.items():
        assert re.search(r"^Verification-Level: (?:ran-produced-output|ran-exit0)$", text, re.MULTILINE), (
            chunk_id
        )
        assert re.search(r"^Verified-With: \S", text, re.MULTILINE), chunk_id
        assert len(_EXAMPLE_FQN_LINE.findall(text)) == 1, chunk_id


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_every_example_chunk_has_a_4096_dim_vector_point(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    vector_index = _generation(pilot)["payload"]["vector_index"]
    assert vector_index["dimension"] == GATEWAY_DIMENSION
    points = vector_index["points"]
    assert {len(point["vector"]) for point in points} == {GATEWAY_DIMENSION}
    point_texts = {str(point["text"]) for point in points}
    missing = sorted(chunk_id for chunk_id, text in _example_chunks(pilot).items() if text not in point_texts)
    assert not missing, missing


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_the_published_upstream_samples_ran_and_carry_their_source(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    commit = _pinned_commit(pilot)
    published = 0
    for sample in _samples(pilot):
        text = _chunk_titled(pilot, sample["title"])
        if text is None:
            continue  # an honest loss (TC-802): see test_every_adopted_sample_is_published_or_listed_as_a_loss
        published += 1
        assert re.search(r"^Provenance: upstream-sample$", text, re.MULTILINE), sample["title"]
        assert re.search(r"^Verification: passed$", text, re.MULTILINE), sample["title"]
        assert re.search(r"^Verification-Level: ran-produced-output$", text, re.MULTILINE), sample["title"]
        assert f"Sample-Source: {sample['source']['path']}@{commit[:7]}\n" in text, sample["title"]
        assert re.search(
            rf"^Upstream sample: adapted from {re.escape(sample['source']['path'])} of the pinned upstream",
            text,
            re.MULTILINE,
        ), sample["title"]
        # the published program is the sidecar program, byte for byte
        assert f"\nExample:\n{sample['code'].strip()}\nSource-Commit: {commit}" in text, sample["title"]
    assert published == pilot.adopted + len(_later_samples(pilot)) - len(_unpublished(pilot))


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_every_adopted_sample_is_published_or_listed_as_a_loss(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    missing = {sample["title"] for sample in _samples(pilot) if _chunk_titled(pilot, sample["title"]) is None}
    unpublished = _unpublished(pilot)
    # a listed loss must be a real one with a stated reason; an unlisted one fails
    assert missing == set(unpublished), (sorted(missing), sorted(unpublished))
    assert all(reason.strip() for reason in unpublished.values()), unpublished


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_the_verification_cache_holds_a_passing_verdict_for_every_published_sample(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    path = REPO_ROOT / "tests" / "fixtures" / "verified_examples" / f"{pilot.key}.json"
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    commit = _pinned_commit(pilot)
    for sample in _samples(pilot):
        if _chunk_titled(pilot, sample["title"]) is None:
            continue
        key_sha256 = _verification_cache_key(pilot, sample)
        passing = [
            entry
            for entry in entries
            if entry["provenance"] == "upstream-sample"
            and entry["library_commit"] == commit
            and entry["code_sha256"] == key_sha256
            and entry["verified"] is True
            and entry["verification_level"] == "ran-produced-output"
        ]
        assert passing, sample["title"]
