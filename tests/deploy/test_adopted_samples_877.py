"""G3/TC-877: pdf/typescript, cells/typescript, pdf/cpp and pdf/python serve upstream samples adopted from their own
repositories (REQ-G3-014).

Appendix C sets a minimum number of served, verified examples per pilot: pdf/typescript 12, cells/typescript 10,
pdf/cpp 11, pdf/python 20. Before this card they served 7, 6, 8 and 19, so the group was 13 examples short. TC-872
added the ``kind: upstream-sample`` entry of the authored sidecar and TC-874 the serving of it; this card adopted
exactly 13 focused programs, one capability each, and regenerated only these four pilots. The material is the
``examples/feature-showcase/`` modules of pdf/typescript, the ``examples/`` modules of cells/typescript, the
``examples/*.cpp`` programs of pdf/cpp and one test of pdf/python (which ships no sample directory). This test pins,
offline from the committed files only, per pilot:

* the served example count meets the pilot's minimum (or, when an adopted sample is honestly lost, the measured
  shortfall is pinned in the pilot's own pin, ``measured_shortfall``, with its reason; none is);
* every example served before this card is still served;
* the sidecar holds the adopted entries, each with a ``source`` block naming the upstream file it was adapted from and
  the pilot's pinned commit, the MIT licence and a stated adaptation, and a title of at most 12 words;
* every example chunk carries ``Verification-Level:`` and ``Verified-With:`` lines and holds exactly one example;
* every example chunk has a 4096-dim vector point;
* every adopted entry is published (honest publish, TC-802: a sample whose run failed or printed nothing is not)
  with the upstream-sample provenance, at the level at which its pilot's verifier runs a program
  (``ran-produced-output`` for typescript, ``ran-exit0`` for cpp and python, whose verifiers judge by the exit code),
  carries a ``Sample-Source:`` line naming its file and the commit, and the verification cache holds a passing
  verdict for it.

TC-893 adopted further samples into pdf/typescript, cells/typescript and pdf/cpp and retitled one example served
before this card. The count, adoption cap and source-path pins below are this card's own entries; every other check
here covers later entries too, each of which must name exactly its file. TC-903: the later entries (title -> file),
the retitles (old -> new), an honest loss (``unpublished_samples``: title -> reason) and a measured shortfall are
the pilot's own pin, so a data card edits only its pilot's file.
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
# The group's measured shortfall before this card (13) plus the one spare example the card allows.
GROUP_ADOPTION_CAP = 14
_EXAMPLE_FQN_LINE = re.compile(r"^FQN: Example: ", re.MULTILINE)


@dataclass(frozen=True)
class Pilot:
    key: str  # <family>_<platform>
    scope: str  # infra/demo-manifests/<scope>
    minimum: int  # Appendix C minimum of served examples
    adopted: int  # upstream-sample entries this card adopted
    source_path: re.Pattern[str]  # the upstream path an adopted entry may name
    level: str  # the level at which an adopted program of this pilot is published
    prints: str  # the call an adopted program prints its result with
    served_before: tuple[str, ...]  # the example titles served before this card


PILOTS = (
    Pilot(
        "pdf_typescript",
        "pdf__typescript__self_extracted",
        12,
        5,
        re.compile(r"examples/feature-showcase/[a-z]+\.ts"),
        "ran-produced-output",
        "console.log(",
        (
            "Create a New PDF from Scratch",
            "Set a two-level bookmark outline, then save, reload and read it back",
            "Create a document, add page text, save, reload and extract it back",
            "Generate QR matrix and Code128 linear barcodes and check real geometry",
            "Fill an AcroForm text field and checkbox, then reload and read values",
            "Convert a PDF to HTML, Markdown and DOCX, even a password-protected one",
            "Add a sticky note and a highlight annotation, reload and read both",
        ),
    ),
    Pilot(
        "cells_typescript",
        "cells__typescript__self_extracted",
        10,
        4,
        re.compile(r"examples/[a-z_]+\.ts"),
        "ran-produced-output",
        "console.log(",
        (
            "Quick Start: save Products in XLSX format, update and reload",
            "Assign hyperlinks of different kinds and confirm their addresses back",
            "Render a file's data as JSON and Markdown text",
            "Apply Font, Fill and Alignment Styles to a Cell and Confirm Them",
            "Add, rename and remove workbook pages, then confirm names after reload",
            "Write typed entries and a calculation expression, then reload and confirm them",
        ),
    ),
    Pilot(
        "pdf_cpp",
        "pdf__cpp__self_extracted",
        11,
        3,
        re.compile(r"examples/[0-9]{2}_[a-z0-9_]+\.cpp"),
        "ran-exit0",
        "std::cout",
        (
            "Quick Start",
            "Create AcroForm Text and Checkbox Fields, Save, and Read Values Back",
            "Record a Highlight Annotation's Contents and Color, Confirm After Reload",
            "Open a Password-Protected Document With the Owner Password",
            "Encrypt a Document With AES-256",
            "Build an Outline (Bookmark) Tree, Save, and Walk It Back After Reload",
            "Build Positioned Text and Recover It With TextFragmentAbsorber After Reload",
            "Encrypt a File With AES-256 and Reopen It With the Password",
        ),
    ),
    Pilot(
        "pdf_python",
        "pdf__python__self_extracted",
        20,
        1,
        re.compile(r"tests/test_[a-z0-9_]+\.py"),
        "ran-exit0",
        "print(",
        (
            "Convert a Document to HTML or Markdown",
            "Draw an Invoice Grid and Verify Its Row Order on Reload",
            "`pages.add()` without a size is US Letter",
            "Render a Page to an Image",
            "Export a Page as SVG",
            "A document loads just as easily from an existing path, in-memory bytes, or a binary stream",
            "Merge Three Documents and Confirm They Land in the Right Order",
            "Edit an input field and checkbox across a save and reload",
            "Merge PDF Files",
            "Set Document Info Metadata and Confirm the File ID Survives Re-save",
            "Apply Resource Limits for Untrusted PDF Input",
            "Build a Table",
            "Draw Paths and Hold a Graphics State",
            "Put a Watermark on a Layer, Then Resolve It",
            "Extract Text From a PDF",
            "Run a Batch Workflow With the Plugin Layer",
            "Quick Start",
            "Build a Bookmark Outline With a Nested Child, Confirm After Reload",
            "Render a Page Whose Fonts Are Not Embedded",
        ),
    ),
)
PILOTS_BY_KEY = {pilot.key: pilot for pilot in PILOTS}

# Test-suite scaffolding and external inputs an adapted standalone program must not carry.
_SCAFFOLDING = (
    "describe(",
    "expect(",
    "import.meta",
    "TEST(",
    "ASSERT_",
    "argv",
    "unittest",
    "pytest",
    "tmp_path",
    "testdata",
    "input.pdf",
    "sample.pdf",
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
    """The ``code_sha256`` the ingestion keys a sidecar program's verdict on (``build_chunks._cache_key_text``): for
    typescript, cpp and python the program itself."""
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


def _retitled(pilot: Pilot) -> dict[str, str]:
    """old title -> new title of the examples served before this card that now carry a title naming the words a
    caller types (same program; the pilot's pin)."""
    return dict(pilot_pins.pin(pilot.key).get("retitled_examples", {}))


def _unpublished(pilot: Pilot) -> dict[str, str]:
    """Honest publish (TC-802): an adopted sample whose run failed or printed nothing is not published. title ->
    reason, from the pilot's pin; none was lost when this card regenerated the pilots."""
    return dict(pilot_pins.pin(pilot.key).get("unpublished_samples", {}))


def _own_samples(pilot: Pilot) -> list[dict[str, Any]]:
    """The samples this card (TC-877) adopted."""
    return [sample for sample in _samples(pilot) if sample["title"] not in _later_samples(pilot)]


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
        assert pilot.prints in sample["code"], sample["title"]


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
        assert re.search(rf"^Verification-Level: {pilot.level}$", text, re.MULTILINE), sample["title"]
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
            and entry["verification_level"] == pilot.level
        ]
        assert passing, sample["title"]
