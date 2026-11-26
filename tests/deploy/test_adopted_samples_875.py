"""G3/TC-875: cells/rust, pdf/go and cells/go serve upstream samples adopted from their own repositories (REQ-G3-014).

Appendix C sets a minimum number of served, verified examples per pilot: cells/rust 15, pdf/go 16, cells/go 14.
Before this card they served 6, 11 and 12. TC-872 added the ``kind: upstream-sample`` entry of the authored sidecar
and TC-874 the serving of it; this card adopted focused programs, one capability each, adapted from the ``samples/``
(cells/rust), ``_examples/`` (pdf/go) and ``examples/`` (cells/go) directories of the pinned upstream repositories,
and regenerated only those three pilots. This test pins, offline from the committed files only, per pilot:

* the served example count meets the pilot's minimum (or, when an adopted sample is honestly lost, the measured
  shortfall is pinned in the pilot's own pin, ``measured_shortfall``, with its reason; none is);
* the sidecar holds the adopted entries, each with a ``source`` block naming the upstream file it was adapted from and
  the pilot's pinned commit, the MIT licence and a stated adaptation, and a title of at most 12 words;
* every example chunk carries ``Verification-Level:`` and ``Verified-With:`` lines and holds exactly one example;
* every example chunk has a 4096-dim vector point;
* every adopted entry is published (honest publish, TC-802: a sample whose run failed or printed nothing is not)
  with the upstream-sample provenance and a ``Sample-Source:`` line naming its file and the commit, and the
  verification cache holds a passing verdict for it.

TC-893 adopted further samples into cells/rust and pdf/go (from ``samples/``, the README and the repository's own
tests). The count and source-path pins below are this card's own entries; every other check here covers later
entries too, and each of them must name exactly its file. TC-903: the later entries (title -> file), an honest loss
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

from foss_mcp.indexing.example_candidates import normalised_code_sha256
from tests.conformance import pilot_pins

REPO_ROOT = Path(__file__).resolve().parents[2]
VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"
GATEWAY_DIMENSION = 4096
_EXAMPLE_FQN_LINE = re.compile(r"^FQN: Example: ", re.MULTILINE)


@dataclass(frozen=True)
class Pilot:
    key: str  # <family>_<platform>
    scope: str  # infra/demo-manifests/<scope>
    minimum: int  # Appendix C minimum of served examples
    adopted: int  # upstream-sample entries this card adopted
    source_path: re.Pattern[str]  # the upstream path an adopted entry may name


PILOTS = (
    Pilot("cells_rust", "cells__rust__self_extracted", 15, 11, re.compile(r"samples/[a-z_]+\.rs")),
    Pilot("pdf_go", "pdf__go__self_extracted", 16, 6, re.compile(r"_examples/[a-z_]+/main\.go")),
    Pilot("cells_go", "cells__go__self_extracted", 14, 3, re.compile(r"examples/[a-z_]+/main\.go")),
)
PILOTS_BY_KEY = {pilot.key: pilot for pilot in PILOTS}

_SCAFFOLDING = (
    "testdata/",
    "result_files/",
    "outputfiles/",
    "os.Args",
    "flag.Parse",
    "mod common",
    "common::",
)


def _pinned_commit(pilot: Pilot) -> str:
    values = yaml.safe_load(VALUES.read_text(encoding="utf-8"))
    for entry in values["ingestion"]["pilots"]:
        if f"{entry['family']}_{entry['platform']}" == pilot.key:
            return str(entry["library"]["commit"])
    raise AssertionError(f"{pilot.key} is not a pilot in values.yaml")


def _sidecar(pilot: Pilot) -> dict[str, Any]:
    path = REPO_ROOT / "tests" / "fixtures" / "furnished" / pilot.key / "authored_examples.yaml"
    return yaml.safe_load(path.read_bytes().decode("utf-8"))


def _samples(pilot: Pilot) -> list[dict[str, Any]]:
    return [example for example in _sidecar(pilot)["examples"] if example.get("kind") == "upstream-sample"]


def _later_samples(pilot: Pilot) -> dict[str, str]:
    """title -> upstream file of the samples adopted into *pilot* after this card (the pilot's pin)."""
    return dict(pilot_pins.pin(pilot.key).get("later_samples", {}))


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
def test_the_sidecar_adopts_the_samples_with_a_source_block_at_the_pinned_commit(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    commit = _pinned_commit(pilot)
    assert _sidecar(pilot)["library_commit"] == commit
    samples = _samples(pilot)
    later = _later_samples(pilot)
    assert len([sample for sample in samples if sample["title"] not in later]) == pilot.adopted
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
    titles = [example["title"] for example in examples]
    assert len(set(titles)) == len(titles)
    for title in titles:
        assert len(title.split()) <= 12, title
    codes = [re.sub(r"\s+", " ", example["code"]).strip() for example in examples]
    assert len(set(codes)) == len(codes), "two entries carry the same program"
    for sample in _samples(pilot):
        for word in _SCAFFOLDING:
            assert word not in sample["code"], (sample["title"], word)


@pytest.mark.parametrize("key", PILOTS_BY_KEY)
def test_every_adopted_program_prints_its_result(key: str) -> None:
    pilot = PILOTS_BY_KEY[key]
    for sample in _samples(pilot):
        assert re.search(r"\bprintln!\(|\bfmt\.Print", sample["code"]), sample["title"]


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
def test_the_published_upstream_samples_carry_their_source(key: str) -> None:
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
        assert f"Sample-Source: {sample['source']['path']}@{commit[:7]}\n" in text, sample["title"]
        assert re.search(
            rf"^Upstream sample: adapted from {re.escape(sample['source']['path'])} of the pinned upstream",
            text,
            re.MULTILINE,
        ), sample["title"]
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
        # A cache entry is keyed on the program text the verifier keyed it with: for rust that is the sidecar code
        # itself; for go the key covers the verifier's own assembly and the sidecar program is ``assembled_source``.
        passing = [
            entry
            for entry in entries
            if entry["provenance"] == "upstream-sample"
            and entry["library_commit"] == commit
            and sample["code_sha256"]
            in {entry["code_sha256"], normalised_code_sha256(str(entry.get("assembled_source", "")))}
            and entry["verified"] is True
            and entry["verification_level"] in {"ran-produced-output", "ran-exit0"}
        ]
        assert passing, sample["title"]
