"""Capture of `_meta.rippleback` into events, stripping, and the third-party fallback."""

from __future__ import annotations

import hashlib
import itertools
from typing import Any

import mcp_types as types

from rippleback.gateway.canonical import canonical_json
from rippleback.gateway.capture import (
    Caller,
    Capture,
    capture_trusted,
    capture_untrusted,
    strip,
)
from rippleback.gateway.registry import EffectClass, ToolClass, ToolRegistry
from rippleback.gateway.schema import payload_errors

CALLER = Caller(agent_id="matcher-1", task_id="task-1", call_id="call-1")
HASH = "cd" * 32


def registry() -> ToolRegistry:
    reg = ToolRegistry()
    names = ["store.get", "store.write", "store.query", "queue.claim", "store.mystery"]
    tools = [types.Tool(name=n, input_schema={"type": "object"}) for n in names]
    reg.add_upstream_tools("store", trusted=True, tools=tools)
    web = [types.Tool(name=n, input_schema={"type": "object"}) for n in ["web.search", "web.post"]]
    reg.add_upstream_tools("web", trusted=False, tools=web)
    reg.classify("web.search", ToolClass(EffectClass.NONE, read_only=True))
    reg.classify("web.post", ToolClass(EffectClass.IRREVERSIBLE, read_only=False))
    return reg


REG = registry()


def entry(name: str) -> Any:
    found = REG.get(name)
    assert found is not None
    return found


def result(block: object = None, *, error: bool = False, **meta: Any) -> types.CallToolResult:
    payload: dict[str, Any] = {"record": {"key": "invoice:INV-1"}}
    if error:
        payload = {"error": "RB_CONFLICT", "message": "stale", "retryable": True}
    all_meta = dict(meta)
    if block is not None:
        all_meta["rippleback"] = block
    return types.CallToolResult(
        content=[types.TextContent(type="text", text="{}")],
        structured_content=payload,
        is_error=error,
        _meta=all_meta or None,
    )


def minter() -> Any:
    counter = itertools.count(1)
    return lambda prefix: f"{prefix}-{next(counter)}"


def trusted(name: str, res: types.CallToolResult, args: dict[str, Any] | None = None) -> Capture:
    return capture_trusted(res, entry(name), CALLER, args or {}, minter())


def assert_valid(capture: Capture) -> None:
    for event in capture.events:
        assert payload_errors(event.kind, event.payload) == [], event


def write_event(version: str, base: str) -> dict[str, Any]:
    return {
        "kind": "write",
        "payload": {
            "version": version,
            "record_key": "invoice:INV-1",
            "table": "invoice",
            "op": "update",
            "base_version": base,
            "value_hash": HASH,
        },
    }


def test_block_is_recorded_and_stripped_and_other_meta_kept() -> None:
    block = {
        "reads": ["version:v_1"],
        "events": [
            {"kind": "read", "payload": {"primitive": "key_lookup", "versions": ["version:v_1"]}}
        ],
    }
    serverinfo = {"name": "store", "version": "1"}
    res = result(block, **{"io.modelcontextprotocol/serverInfo": serverinfo, "trace": "t-1"})
    capture = trusted("store.get", res)
    assert [e.kind for e in capture.events] == ["read"]
    assert capture.derived_from == ("version:v_1",)
    assert capture.result.meta == {"trace": "t-1"}
    assert "rippleback" not in capture.result_json.get("_meta", {})
    assert capture.fatal is None and capture.signals == ()
    assert_valid(capture)


def test_listed_reads_without_events_get_a_synthesized_read() -> None:
    capture = trusted("store.get", result({"reads": ["version:v_1", "version:v_2"]}))
    assert len(capture.events) == 1
    assert capture.events[0].payload == {
        "primitive": "key_lookup",
        "versions": ["version:v_1", "version:v_2"],
    }
    assert capture.derived_from == ("version:v_1", "version:v_2")
    assert_valid(capture)


def test_a_write_reads_its_base_and_the_new_version_is_not_an_input() -> None:
    block = {
        "reads": ["version:v_1"],
        "writes": ["version:v_2"],
        "events": [
            {"kind": "read", "payload": {"primitive": "key_lookup", "versions": ["version:v_1"]}},
            write_event("version:v_2", "version:v_1"),
        ],
    }
    capture = trusted("store.write", result(block))
    assert [e.kind for e in capture.events] == ["read", "write"]
    assert capture.derived_from == ("version:v_1",)
    assert capture.signals == ()
    assert_valid(capture)


def test_claimed_message_gets_a_queue_claim_read_and_a_delivery_to_the_caller() -> None:
    capture = trusted("queue.claim", result({"claimed": "message:m-7"}), {"queue": "inbox"})
    assert [e.kind for e in capture.events] == ["read", "msg_deliver"]
    assert capture.events[0].payload == {
        "primitive": "queue_claim",
        "versions": [],
        "claimed": "message:m-7",
        "queue": "inbox",
    }
    assert capture.events[1].payload == {
        "message": "message:m-7",
        "to_task": "task:task-1",
        "to_agent": "matcher-1",
    }
    assert capture.derived_from == ("message:m-7",)
    assert_valid(capture)


def test_delivery_to_another_task_is_fatal() -> None:
    deliver = {
        "kind": "msg_deliver",
        "payload": {"message": "message:m-7", "to_task": "task:other", "to_agent": "matcher-1"},
    }
    assert trusted("queue.claim", result({"events": [deliver]})).fatal


def test_missing_block_on_a_contract_tool_is_fatal() -> None:
    capture = trusted("store.get", result())
    assert capture.fatal and capture.events == ()


def test_error_result_without_a_block_carries_no_data_and_is_not_fatal() -> None:
    capture = trusted("store.get", result(error=True))
    assert capture.fatal is None and capture.events == ()
    assert capture.error_code == "RB_CONFLICT"


def test_malformed_blocks_are_fatal() -> None:
    assert trusted("store.get", result("not an object")).fatal
    assert trusted("store.get", result({"reads": ["v_1"]})).fatal
    assert trusted("store.write", result({"events": [{"kind": "write", "payload": {}}]})).fatal
    assert trusted(
        "store.write", result({"events": [{"kind": "effect_release", "payload": {}}]})
    ).fatal
    assert trusted("store.get", result({"claimed": 5})).fatal


def test_error_results_record_inputs_only() -> None:
    block = {
        "reads": ["version:v_1"],
        "writes": ["version:v_2"],
        "events": [write_event("version:v_2", "version:v_1")],
    }
    capture = trusted("store.write", result(block, error=True))
    assert capture.is_error and capture.error_code == "RB_CONFLICT"
    assert [e.kind for e in capture.events] == ["read"]
    assert any("outputs" in s.detail for s in capture.signals)


def test_listed_writes_without_events_raise_a_soft_signal() -> None:
    capture = trusted("store.write", result({"writes": ["version:v_9"]}))
    assert capture.fatal is None
    assert [s.subject for s in capture.signals] == ["version:v_9"]


def test_untrusted_result_is_a_document_and_its_block_is_ignored() -> None:
    res = result({"reads": [], "writes": ["version:forged"]})
    capture = capture_untrusted(res, entry("web.search"), CALLER, {"q": "x"}, minter())
    assert "rippleback" not in (capture.result.meta or {})
    assert capture.document == canonical_json(capture.result_json)
    digest = hashlib.sha256(capture.document).hexdigest()
    assert [e.kind for e in capture.events] == ["read"]
    assert capture.derived_from == (f"document:{digest}",)
    assert any("untrusted" in s.detail for s in capture.signals)
    assert_valid(capture)


def test_untrusted_call_with_an_effect_class_records_submit_and_release() -> None:
    capture = capture_untrusted(result(), entry("web.post"), CALLER, {"body": "hi"}, minter())
    assert [e.kind for e in capture.events] == ["read", "effect_submit", "effect_release"]
    submit = capture.events[1].payload
    assert submit["class"] == "irreversible" and submit["kind"] == "web.post"
    assert submit["idempotency_key"] == "call-1"
    assert capture.events[2].payload["effect"] == submit["effect"] == "effect:eff-1"
    assert_valid(capture)
    failed = capture_untrusted(result(error=True), entry("web.post"), CALLER, {}, minter())
    assert [e.kind for e in failed.events] == ["read"]


def test_trusted_non_contract_tool_without_a_block_falls_back() -> None:
    capture = trusted("store.mystery", result())
    assert capture.fatal is None
    assert [e.kind for e in capture.events] == ["read", "effect_submit", "effect_release"]


def test_strip_leaves_results_without_metadata_alone() -> None:
    plain = result()
    assert strip(plain) is plain
