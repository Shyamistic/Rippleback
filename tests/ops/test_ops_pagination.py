"""Pagination and limit tests for the ops server (contracts/ops_mcp.md section 3)."""

from __future__ import annotations

import json

import pytest

from rippleback.ops.args import Args
from rippleback.ops.envelope import ErrorCode, OpsError
from rippleback.ops.limits import SpendCap
from rippleback.ops.pagination import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SeqPage,
    Window,
    encode_cursor,
    page_result,
    read_window,
    slice_newest_first,
)

FILTERS = {"agent_id": "matcher", "generation": 1}
ENTRIES = [(seq, {"seq": seq, "summary": f"event {seq}"}) for seq in range(1, 251)]


def test_default_and_maximum_page_size() -> None:
    assert read_window(Args({}), FILTERS) == Window(before_seq=None, limit=DEFAULT_LIMIT)
    assert read_window(Args({"limit": 5000}), FILTERS).limit == MAX_LIMIT
    with pytest.raises(OpsError) as caught:
        read_window(Args({"limit": 0}), FILTERS)
    assert caught.value.code is ErrorCode.INVALID_INPUT


def test_pages_walk_newest_first_without_gaps_or_repeats() -> None:
    seen: list[int] = []
    cursor: str | None = None
    while True:
        window = read_window(Args({"limit": 100, "cursor": cursor}), FILTERS)
        result = page_result(slice_newest_first(ENTRIES, window), FILTERS)
        assert result["returned"] == len(result["items"])
        seen.extend(item["seq"] for item in result["items"])
        cursor = result["next_cursor"]
        if cursor is None:
            break
    assert seen == list(range(250, 0, -1))


def test_a_cursor_is_bound_to_its_filters() -> None:
    cursor = encode_cursor(10, FILTERS)
    assert read_window(Args({"cursor": cursor}), FILTERS).before_seq == 10
    for other in (
        {"agent_id": "payments", "generation": 1},
        {"agent_id": "matcher", "generation": 2},
    ):
        with pytest.raises(OpsError) as caught:
            read_window(Args({"cursor": cursor}), other)
        assert caught.value.code is ErrorCode.INVALID_INPUT
        assert "start again without a cursor" in caught.value.message


@pytest.mark.parametrize("cursor", ["garbage", "!!!", "YzF8eHx5"])
def test_a_foreign_cursor_is_plain_invalid_input(cursor: str) -> None:
    with pytest.raises(OpsError) as caught:
        read_window(Args({"cursor": cursor}), FILTERS)
    assert caught.value.code is ErrorCode.INVALID_INPUT


def test_results_are_bounded_to_sixty_thousand_characters() -> None:
    big = [(seq, {"seq": seq, "summary": "x" * 2_000}) for seq in range(1, 101)]
    result = page_result(slice_newest_first(big, Window(None, 100)), FILTERS)
    assert len(json.dumps(result)) < 60_000
    assert 0 < result["returned"] < 100
    assert result["next_cursor"] is not None
    follow = read_window(Args({"cursor": result["next_cursor"], "limit": 100}), FILTERS)
    assert follow.before_seq == result["items"][-1]["seq"]


def test_last_page_has_no_cursor() -> None:
    result = page_result(SeqPage(items=[(1, {"seq": 1})], has_more=False), FILTERS)
    assert result == {"items": [{"seq": 1}], "next_cursor": None, "returned": 1}


def test_spend_cap_reports_and_degrades_in_plain_words() -> None:
    cap = SpendCap(cap_minor=500, currency="USD")
    assert not cap.exhausted
    assert cap.snapshot() == {"used_minor": 0, "cap_minor": 500, "currency": "USD"}
    cap.record_usage(500)
    assert cap.exhausted
    note = cap.note()
    assert note["status"] == "limit_reached"
    assert note["retry_after_seconds"] > 0
    assert "budget" in note["note"]


def test_zero_cap_means_no_model_spend() -> None:
    assert SpendCap(cap_minor=0, currency="INR").exhausted


@pytest.mark.parametrize(("cap", "currency"), [(-1, "USD"), (10, "usd"), (10, "DOLLARS")])
def test_spend_cap_rejects_bad_configuration(cap: int, currency: str) -> None:
    with pytest.raises(ValueError):
        SpendCap(cap_minor=cap, currency=currency)
