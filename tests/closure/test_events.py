"""Event parsing and the input/output split of closure_spec.md sections 2 and 4."""

from __future__ import annotations

from typing import Any

import pytest

from rippleback.closure.events import (
    MalformedEventError,
    parse_event,
    task_input,
    task_output,
)
from rippleback.closure.refs import InvalidRefError, check_ref, config_ref, task_ref

from .logbuilder import LogBuilder
from .schema import FIXTURES, closure_examples, load_json, schema_errors


def one(build: LogBuilder) -> Any:
    return parse_event(build.events[-1])


def test_every_fixture_event_parses() -> None:
    bodies = [body for example in closure_examples() for body in example["log"]]
    bodies += load_json(FIXTURES / "events" / "incident_inc_0007.json")
    for body in bodies:
        event = parse_event(body)
        assert event.seq == body["seq"]
        io = task_input(event), task_output(event)
        assert io.count(None) >= 1


def test_builder_emits_schema_valid_bodies() -> None:
    b = LogBuilder()
    b.config_change("cfg1")
    b.task_start("t1", "cfg1", parent_message="message:m0")
    b.read("t1", ["version:v1"], ["invoice:INV1"])
    b.memory_get("t1", ["version:mem1"])
    b.doc_get("t1", ["document:d1"])
    b.claim("t1", "message:m0")
    b.deliver("t1", "message:m0")
    b.query("t1", "invoice", ["status"], ["version:v1"])
    b.tool_call("t1", "c1")
    b.tool_result("t1", "c1", ["version:v1"])
    b.write("t1", "version:v2", "invoice:INV1", base="version:v1")
    b.write("t1", "version:v3", "invoice:INV2", op="create")
    b.send("t1", "message:m1")
    b.effect("t1", "effect:e1")
    b.release("effect:e1")
    b.spawn("t1", "t2", from_message="message:m1")
    b.task_end("t1")
    assert schema_errors(b.events) == []


@pytest.mark.parametrize(
    ("build", "kind", "refs"),
    [
        (lambda b: b.read("t", ["version:a", "version:b"]), "read", ("version:a", "version:b")),
        (lambda b: b.memory_get("t", ["version:m"]), "read", ("version:m",)),
        (
            lambda b: b.doc_get("t", ["document:d"], ["version:v"]),
            "read",
            ("document:d", "version:v"),
        ),
        (lambda b: b.claim("t", "message:m", versions=["version:x"]), "read", ("message:m",)),
        (lambda b: b.deliver("t", "message:m"), "msg_deliver", ("message:m",)),
        (lambda b: b.tool_result("t", "c", ["version:v", "task:u"]), "tool_result", None),
        (lambda b: b.task_start("t", "cfg_7"), "task_start", ("config:cfg_7",)),
        (
            lambda b: b.query("t", "invoice", ["status"], ["version:r1", "version:r2"]),
            "predicate_read",
            ("version:r1", "version:r2"),
        ),
    ],
)
def test_input_refs_follow_section_4(build: Any, kind: str, refs: tuple[str, ...] | None) -> None:
    b = LogBuilder()
    build(b)
    inp = task_input(one(b))
    assert inp is not None
    assert inp.kind == kind
    assert inp.task_id == "t"
    expected = refs if refs is not None else ("version:v", "task:u")
    assert inp.refs == expected
    assert task_output(one(b)) is None


def test_queue_claim_is_touched_only_by_its_claimed_item() -> None:
    b = LogBuilder()
    b.claim("t", "queue_item:qi_1", versions=["version:other"])
    inp = task_input(one(b))
    assert inp is not None and inp.is_queue_claim
    assert inp.refs == ("queue_item:qi_1",)


def test_predicate_phantom_flag_is_fields_meet_mutable_fields() -> None:
    b = LogBuilder()
    b.query("t", "invoice", ["status", "invoice_number"], [])
    b.query("t", "invoice", ["invoice_number"], [])
    b.query("t", "invoice", ["status"], [], mutable=[])
    flags = [task_input(parse_event(body)) for body in b.events]
    assert [f is not None and f.phantom for f in flags] == [True, False, False]
    assert all(f is not None and f.table == "invoice" for f in flags)


@pytest.mark.parametrize(
    ("build", "kind", "product"),
    [
        (lambda b: b.write("t", "version:v", "invoice:I", base="version:u"), "write", "version:v"),
        (lambda b: b.send("t", "message:m"), "msg_send", "message:m"),
        (lambda b: b.effect("t", "effect:e"), "effect_submit", "effect:e"),
        (lambda b: b.spawn("t", "child", "message:m"), "spawn", "task:child"),
    ],
)
def test_output_products_follow_r3(build: Any, kind: str, product: str) -> None:
    b = LogBuilder()
    build(b)
    out = task_output(one(b))
    assert out is not None
    assert (out.kind, out.product, out.task_id) == (kind, product, "t")
    assert task_input(one(b)) is None


def test_write_carries_table_key_op_and_base() -> None:
    b = LogBuilder()
    b.write("t", "version:v_tomb", "vendor_bank_account:VBA7", op="delete", base="version:v0")
    out = task_output(one(b))
    assert out is not None
    assert (out.table, out.record_key, out.op, out.base_version) == (
        "vendor_bank_account",
        "vendor_bank_account:VBA7",
        "delete",
        "version:v0",
    )


@pytest.mark.parametrize(
    "kind_builder",
    [
        lambda b: b.tool_call("t", "c"),
        lambda b: b.task_end("t"),
        lambda b: b.release("effect:e"),
        lambda b: b.config_change("cfg"),
    ],
)
def test_other_kinds_are_neither_inputs_nor_outputs(kind_builder: Any) -> None:
    b = LogBuilder()
    kind_builder(b)
    event = one(b)
    assert task_input(event) is None
    assert task_output(event) is None


def body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "seq": 3,
        "ts": "2026-11-27T09:00:00Z",
        "agent_id": "a",
        "task_id": "t",
        "kind": "read",
        "payload": {"primitive": "key_lookup", "versions": ["version:v"]},
    }
    base.update(changes)
    return base


@pytest.mark.parametrize(
    "bad",
    [
        body(seq=0),
        body(seq="3"),
        body(seq=True),
        body(kind="teleport"),
        body(ts=None),
        body(epoch=-1),
        body(payload=[]),
        body(agent_id="has space"),
    ],
)
def test_malformed_envelopes_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(MalformedEventError):
        parse_event(bad)


@pytest.mark.parametrize(
    "bad",
    [
        body(task_id=None),
        body(payload={"primitive": "peek", "versions": []}),
        body(payload={"primitive": "key_lookup", "versions": ["v_no_kind"]}),
        body(payload={"primitive": "key_lookup", "versions": ["document:d"]}),
        body(payload={"primitive": "queue_claim", "versions": [], "queue": "q"}),
        body(kind="msg_deliver", payload={"message": "message:m", "to_task": "task:other"}),
        body(kind="write", payload={"version": "version:v", "table": "t", "record_key": "t:1"}),
        body(kind="predicate_read", payload={"table": "invoice", "predicate": "status"}),
        body(kind="task_start", payload={"task": "task:t", "config_version": "bad id"}),
    ],
)
def test_malformed_payloads_are_rejected(bad: dict[str, Any]) -> None:
    event = parse_event(bad)
    with pytest.raises(MalformedEventError):
        task_input(event)
        task_output(event)


def test_payload_is_a_read_only_deep_copy() -> None:
    raw = body()
    event = parse_event(raw)
    raw["payload"]["versions"].append("version:later")
    assert event.payload["versions"] == ("version:v",)
    with pytest.raises(TypeError):
        event.payload["primitive"] = "doc_get"  # type: ignore[index]


def test_reference_helpers() -> None:
    assert check_ref("queue_item:qi_1") == "queue_item:qi_1"
    assert task_ref("t_pay1") == "task:t_pay1"
    assert config_ref("cfg_pay_v2") == "config:cfg_pay_v2"
    for bad in ["", "version:", "versions:v", "version:" + "x" * 129, "task:a b", 7]:
        with pytest.raises(InvalidRefError):
            check_ref(bad)
    with pytest.raises(InvalidRefError):
        check_ref("message:m", "version")
