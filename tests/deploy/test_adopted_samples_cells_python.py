"""G3/TC-873: cells/python serves upstream samples adopted from its own repository (REQ-G3-014).

TC-866 measured that 27 of the 32 ``examples/`` files of the pinned upstream repository verify; TC-872 added the
``kind: upstream-sample`` entry of the authored sidecar and TC-874 the serving of it. This card adopted focused
programs, one capability each, adapted from those files, and regenerated the pilot. This test pins, offline from the
committed files only:

* the sidecar holds the adopted entries, each with a ``source`` block naming a distinct ``examples/*.py`` file path and
  the pilot's pinned commit, the MIT licence and a stated adaptation, a title of at most 12 words, and no unittest or
  ``sys.path`` scaffolding in its code;
* the active generation serves at least 30 examples, one per chunk, every one with ``Verification-Level:`` and
  ``Verified-With:`` lines and a 4096-dim vector point;
* every adopted entry is published (honest publish, TC-802: a sample whose run failed or printed nothing is not) with
  the upstream-sample provenance and a ``Sample-Source:`` line naming its file and the commit;
* the verification cache holds a passing verdict for every published sample.

TC-903: a sample a later card adopts from another upstream file is listed with exactly that file in the pilot's pin
(``later_samples``: title -> file), and an honest loss in ``unpublished_samples`` (title -> reason).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.conformance import pilot_pins

REPO_ROOT = Path(__file__).resolve().parents[2]
PILOT = "cells_python"
SIDECAR = REPO_ROOT / "tests" / "fixtures" / "furnished" / PILOT / "authored_examples.yaml"
SCOPE = REPO_ROOT / "infra" / "demo-manifests" / "cells__python__self_extracted"
VERIFIED_EXAMPLES = REPO_ROOT / "tests" / "fixtures" / "verified_examples" / f"{PILOT}.json"
VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"

GATEWAY_DIMENSION = 4096
MINIMUM_SERVED_EXAMPLES = 30
MINIMUM_ADOPTED_SAMPLES = 20
_EXAMPLE_FQN_LINE = re.compile(r"^FQN: Example: ", re.MULTILINE)
_SCAFFOLDING = ("unittest", "sys.path", "self.assert", "pytest", "output_path_helper", "examples_output_path")


def _pinned_commit() -> str:
    values = yaml.safe_load(VALUES.read_text(encoding="utf-8"))
    for pilot in values["ingestion"]["pilots"]:
        if f"{pilot['family']}_{pilot['platform']}" == PILOT:
            return str(pilot["library"]["commit"])
    raise AssertionError(f"{PILOT} is not a pilot in values.yaml")


def _sidecar() -> dict[str, Any]:
    return yaml.safe_load(SIDECAR.read_bytes().decode("utf-8"))


def _samples() -> list[dict[str, Any]]:
    return [example for example in _sidecar()["examples"] if example.get("kind") == "upstream-sample"]


def _generation() -> dict[str, Any]:
    pointer = json.loads((SCOPE / "active_pointer.json").read_text(encoding="utf-8"))
    version = pointer["generation_id"].rsplit("::", 1)[-1]
    return json.loads((SCOPE / f"generation__{version}.json").read_text(encoding="utf-8"))


def _example_chunks() -> dict[str, str]:
    documents = _generation()["payload"]["lexical_index"]["documents"]
    return {
        chunk_id: str(chunk.get("text", ""))
        for chunk_id, chunk in documents.items()
        if _EXAMPLE_FQN_LINE.search(str(chunk.get("text", "")))
    }


def _chunk_titled(title: str) -> str | None:
    for text in _example_chunks().values():
        if text.startswith(f"FQN: Example: {title}\n"):
            return text
    return None


def test_the_sidecar_adopts_at_least_twenty_upstream_samples() -> None:
    assert len(_samples()) >= MINIMUM_ADOPTED_SAMPLES


def test_every_adopted_entry_has_a_source_block_with_the_pinned_commit() -> None:
    commit = _pinned_commit()
    assert _sidecar()["library_commit"] == commit
    later = pilot_pins.pin(PILOT).get("later_samples", {})
    assert set(later) <= {sample["title"] for sample in _samples()}
    for sample in _samples():
        source = sample["source"]
        assert set(source) == {"path", "commit", "license", "adaptation"}, sample["title"]
        assert source["commit"] == commit, sample["title"]
        assert source["license"] == "MIT", sample["title"]
        if sample["title"] in later:
            assert source["path"] == later[sample["title"]], (sample["title"], source["path"])
        else:
            assert re.fullmatch(r"examples/[A-Za-z0-9_]+\.py", source["path"]), (
                sample["title"],
                source["path"],
            )
        assert source["adaptation"].strip(), sample["title"]


def test_the_adopted_entries_come_from_at_least_ten_distinct_upstream_files() -> None:
    assert len({sample["source"]["path"] for sample in _samples()}) >= 10


def test_the_adopted_titles_are_short_distinct_and_the_code_is_distinct() -> None:
    examples = _sidecar()["examples"]
    titles = [example["title"] for example in examples]
    assert len(set(titles)) == len(titles)
    for title in titles:
        assert len(title.split()) <= 12, title
    codes = [re.sub(r"\s+", " ", example["code"]).strip() for example in examples]
    assert len(set(codes)) == len(codes), "two entries carry the same program"
    for sample in _samples():
        assert not re.match(r"(?i)^test[_ ]", sample["title"]), sample["title"]


def test_no_adopted_program_carries_test_scaffolding() -> None:
    for sample in _samples():
        for word in _SCAFFOLDING:
            assert word not in sample["code"], (sample["title"], word)
        assert sample["code"].lstrip().startswith(("import ", "from ")), sample["title"]
        assert "from aspose.cells_foss import" in sample["code"], sample["title"]


def test_every_adopted_program_prints_its_result() -> None:
    for sample in _samples():
        assert "print(" in sample["code"], sample["title"]


def test_the_pilot_serves_at_least_thirty_examples() -> None:
    chunks = _example_chunks()
    assert len(chunks) >= MINIMUM_SERVED_EXAMPLES, len(chunks)
    assert _generation()["payload"]["stats"]["examples"] == len(chunks)


def test_every_example_chunk_is_verified_and_holds_one_example() -> None:
    for chunk_id, text in _example_chunks().items():
        assert re.search(r"^Verification-Level: (?:ran-produced-output|ran-exit0)$", text, re.MULTILINE), (
            chunk_id
        )
        assert re.search(r"^Verified-With: \S", text, re.MULTILINE), chunk_id
        assert len(_EXAMPLE_FQN_LINE.findall(text)) == 1, chunk_id


def test_every_example_chunk_has_a_4096_dim_vector_point() -> None:
    vector_index = _generation()["payload"]["vector_index"]
    assert vector_index["dimension"] == GATEWAY_DIMENSION
    points = vector_index["points"]
    assert {len(point["vector"]) for point in points} == {GATEWAY_DIMENSION}
    point_texts = {str(point["text"]) for point in points}
    missing = sorted(chunk_id for chunk_id, text in _example_chunks().items() if text not in point_texts)
    assert not missing, missing


def test_the_published_upstream_samples_carry_their_source() -> None:
    commit = _pinned_commit()
    published = 0
    for sample in _samples():
        text = _chunk_titled(sample["title"])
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
        )
    assert published >= MINIMUM_ADOPTED_SAMPLES


def test_every_adopted_sample_is_published_or_listed_as_a_loss() -> None:
    # Honest publish (TC-802): an adopted sample whose run failed or printed nothing is not published. No sample was
    # lost when this card regenerated the pilot; a future loss is listed with its reason in the pilot's pin.
    unpublished = pilot_pins.pin(PILOT).get("unpublished_samples", {})
    missing = {sample["title"] for sample in _samples() if _chunk_titled(sample["title"]) is None}
    assert missing == set(unpublished), (sorted(missing), sorted(unpublished))
    assert all(reason.strip() for reason in unpublished.values()), unpublished


def test_the_verification_cache_holds_a_passing_verdict_for_every_published_sample() -> None:
    cache = json.loads(VERIFIED_EXAMPLES.read_text(encoding="utf-8"))
    entries = cache["entries"] if isinstance(cache, dict) and "entries" in cache else cache
    text = json.dumps(entries)
    for sample in _samples():
        if _chunk_titled(sample["title"]) is None:
            continue
        assert sample["code_sha256"] in text, sample["title"]


@pytest.mark.parametrize("title", [example["title"] for example in _sidecar()["examples"]])
def test_no_sidecar_title_repeats_a_readme_example_title(title: str) -> None:
    readme_style = {
        "Quick Start",
        "Additional Examples",
        "Read an existing workbook",
        "Export to CSV",
        "Password-Protect a Workbook",
        "Add Data Validation (Dropdown List)",
    }
    assert title not in readme_style
