"""G3/TC-906 (REQ-G3-008, REQ-G3-013; review finding F13): when the response size cap leaves matches of a paged
answer out, ``next_offset`` points at the first one left out, so that following it returns every match once.

The real server's pages are walked by ``tests/deploy/test_review4_ledger.py`` (row RD4-013); these tests state the
rule on small made-up answers.
"""

from __future__ import annotations

from typing import Any

import pytest

from foss_mcp.mcp.response_budget import apply_budget


def _match(number: int, *, total: int, next_offset: int | None, bulk: int = 4000) -> dict[str, Any]:
    return {
        "doc_id": f"doc-{number}",
        "text": f"FQN: pkg.Type{number}\nKind: class",
        # a field the budget never excerpts, so that only a few matches fit one answer
        "known_defects": ["y" * bulk],
        "total_matches": total,
        "next_offset": next_offset,
    }


def _page(offset: int, size: int, total: int, bulk: int = 4000) -> list[dict[str, Any]]:
    following = offset + size if offset + size < total else None
    return [
        _match(number, total=total, next_offset=following, bulk=bulk)
        for number in range(offset, min(offset + size, total))
    ]


def _served(payload: object) -> tuple[Any, dict[str, int]]:
    return apply_budget("search_symbols", payload, query=None, family="pdf")


@pytest.mark.parametrize("offset", [0, 20, 90], ids=["first-page", "middle-page", "last-page"])
def test_next_offset_follows_the_last_match_received(offset: int) -> None:
    page = _page(offset, 10, 100)

    result, notes = _served(page)

    assert notes["omitted_items"] > 0 and len(result) == len(page) - notes["omitted_items"]
    assert {item["next_offset"] for item in result} == {offset + len(result)}
    assert [item["doc_id"] for item in result] == [item["doc_id"] for item in page[: len(result)]]
    # the input is never changed
    assert page == _page(offset, 10, 100)


@pytest.mark.parametrize("offset", [0, 90], ids=["more-pages", "last-page"])
def test_a_page_that_fits_keeps_its_own_next_offset(offset: int) -> None:
    page = _page(offset, 10, 100, bulk=10)

    result, notes = _served(page)

    assert notes["omitted_items"] == 0
    assert [item["next_offset"] for item in result] == [item["next_offset"] for item in page]


@pytest.mark.parametrize("size", [1, 3, 10, 57, 100])
def test_following_next_offset_returns_every_match_exactly_once(size: int) -> None:
    total = 57
    received: list[str] = []
    offset: int | None = 0
    while offset is not None:
        result, _notes = _served(_page(offset, size, total))
        received += [item["doc_id"] for item in result]
        following = result[0]["next_offset"]
        assert following is None or following > offset
        offset = following

    assert received == [f"doc-{number}" for number in range(total)]


def test_a_repeat_removed_from_the_page_counts_as_received() -> None:
    page = _page(0, 10, 100)
    page[1] = {**page[0], "doc_id": "doc-1"}  # the same text twice: the second is removed as a repeat

    result, notes = _served(page)

    assert notes["deduplicated_items"] == 1 and notes["omitted_items"] > 0
    assert {item["next_offset"] for item in result} == {len(result) + 1}
    assert result[1]["doc_id"] == "doc-2"


def test_the_symbols_inside_a_lookup_answer_point_at_the_first_one_left_out() -> None:
    explained = _page(0, 2, 40, bulk=13000)
    named = {**_match(99, total=1, next_offset=None, bulk=13000), "total_matches": 0}
    payload = {"symbols": [*explained, named], "doc_matches": []}

    result, notes = _served(payload)

    assert notes["omitted_items"] == 2
    assert [(item["doc_id"], item["next_offset"]) for item in result["symbols"]] == [("doc-0", 1)]


def test_a_symbol_that_belongs_to_no_page_is_not_given_a_next_offset() -> None:
    named = [{**_match(n, total=1, next_offset=None, bulk=13000), "total_matches": 0} for n in range(3)]

    result, notes = _served({"symbols": named})

    assert notes["omitted_items"] == 2
    assert [item["next_offset"] for item in result["symbols"]] == [None]


def test_a_list_that_is_not_paged_gains_no_next_offset() -> None:
    documents = [{"doc_id": f"doc-{n}", "text": f"Heading {n}", "extra": "z" * 9000} for n in range(6)]

    result, notes = _served(documents)

    assert notes["omitted_items"] > 0
    assert all("next_offset" not in item for item in result)
