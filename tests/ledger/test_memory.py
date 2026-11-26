"""Unit coverage for the offline ledger implementation."""

from __future__ import annotations

from rippleback.ledger import EventIn, InMemoryLedger


def event(number: int) -> EventIn:
    return EventIn(
        ts=f"2026-11-27T09:00:{number % 60:02d}Z",
        agent_id="agent_a",
        task_id=f"task_{number}",
        kind="tool_result",
        payload={
            "call_id": f"call_{number}",
            "tool": "store.get",
            "status": "ok",
            "result_hash": f"{number:064x}",
            "derived_from": [],
        },
    )


def test_memory_group_append_and_verify_ten_thousand_events() -> None:
    ledger = InMemoryLedger()
    refs = ledger.append_many([event(number) for number in range(10_000)])

    assert len(refs) == 10_000
    assert refs[0].seq == 1
    assert refs[-1].seq == 10_000
    report = ledger.verify_chain()
    assert report.valid
    assert report.events_checked == 10_000
    assert report.head_hash == refs[-1].hash


def test_memory_detects_an_edited_event() -> None:
    ledger = InMemoryLedger()
    ledger.append(event(1))
    ledger._events[0]["payload"] = {"call_id": "edited"}

    report = ledger.verify_chain()

    assert not report.valid
    assert any(error.code == "E_PAYLOAD_HASH" for error in report.errors)
