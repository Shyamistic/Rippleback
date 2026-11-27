"""Gateway-built events match the contract, and the fake ledger chains them as D00-01 says."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rippleback.gateway import events
from rippleback.gateway._fakes import FakeDocumentStore, FakeLedger
from rippleback.gateway.events import PendingEvent
from rippleback.gateway.schema import event_errors, payload_errors

FIXTURE = Path(__file__).resolve().parents[2] / "contracts/fixtures/events/incident_inc_0007.json"
HASH = "ab" * 32


def test_fake_ledger_reproduces_the_contract_fixture_chain() -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ledger = FakeLedger()
    chain = {"seq", "payload_hash", "prev_hash", "hash"}
    refs = ledger.append_many([{k: v for k, v in e.items() if k not in chain} for e in fixture])
    assert ledger.events() == fixture
    assert refs[-1].hash == fixture[-1]["hash"]
    assert ledger.verify()


def test_fake_ledger_rejects_sealed_input_and_can_fail_on_demand() -> None:
    ledger = FakeLedger()
    with pytest.raises(ValueError):
        ledger.append({"ts": "2026-12-09T09:00:00.000Z", "kind": "alert", "payload": {}, "seq": 4})
    ledger.fail_next = True
    with pytest.raises(OSError):
        ledger.append(PendingEvent("task_end", {}).body("2026-12-09T09:00:00.000Z"))
    assert len(ledger) == 0


def task_body(kind: str, payload: dict[str, object]) -> dict[str, object]:
    return PendingEvent(kind, payload, "matcher-1", "task-1", epoch=1).body(
        "2026-12-09T09:00:00.000Z"
    )


BUILT = [
    (
        "task_start",
        events.task_start(
            task_id="task-1",
            role="matcher",
            config_version="cfg-1",
            context_id="ctx-1",
            parent_message="message:m-1",
            redo_of=None,
            spec_hash=HASH,
        ),
    ),
    (
        "tool_call",
        events.tool_call(
            call_id="call-1",
            tool="store.get",
            args_hash=HASH,
            protocol_version="2026-07-28",
            effect_class="none",
            read_only=True,
            decision="allow",
        ),
    ),
    (
        "tool_result",
        events.tool_result(
            call_id="call-1",
            tool="store.get",
            status="error",
            error_code="RB_FENCED",
            result_hash=HASH,
            derived_from=["version:v_1", "version:v_1", "document:" + HASH],
        ),
    ),
    ("read", events.read(primitive="key_lookup", versions=["version:v_1"])),
    (
        "read",
        events.read(
            primitive="queue_claim", versions=[], claimed="message:m-1", queue="inbox.matcher"
        ),
    ),
    ("msg_deliver", events.msg_deliver(message="message:m-1", task_id="task-1", agent_id="a-1")),
    (
        "effect_submit",
        events.effect_submit(
            effect="effect:e-1",
            kind="web.post",
            effect_class="irreversible",
            idempotency_key="call-1",
            args_hash=HASH,
        ),
    ),
    ("effect_release", events.effect_release(effect="effect:e-1", outcome="executed")),
    ("task_end", events.task_end(task_id="task-1", status="quarantined", detail="hard signal")),
    (
        "bypass_attempt",
        events.bypass_attempt(
            source="rb-w03-agent-1 (172.20.0.5)",
            target="gateway-mcp",
            protocol="mcp",
            outcome="rejected_token",
            detail="expired",
        ),
    ),
]


@pytest.mark.parametrize(("kind", "payload"), BUILT, ids=[kind for kind, _ in BUILT])
def test_built_payloads_validate_against_the_event_schema(
    kind: str, payload: dict[str, object]
) -> None:
    assert payload_errors(kind, payload) == []
    ledger = FakeLedger()
    ledger.append(task_body(kind, payload))
    assert event_errors(ledger.events()[0]) == []


def test_tool_result_derived_from_is_unique_and_ordered() -> None:
    payload = events.tool_result(
        call_id="c",
        tool="t",
        status="ok",
        error_code=None,
        result_hash=HASH,
        derived_from=["version:b", "version:a", "version:b"],
    )
    assert payload["derived_from"] == ["version:b", "version:a"]
    assert "error_code" not in payload


def test_schema_catches_a_bad_payload() -> None:
    errors = payload_errors("write", {"version": "v_1"})
    assert errors and any("required" in error or "does not match" in error for error in errors)


def test_document_store_is_content_addressed() -> None:
    store = FakeDocumentStore()
    first = store.put(b"hello", source="web")
    assert first == store.put(b"hello", source="other")
    assert store.documents[first] == (b"hello", "web")
