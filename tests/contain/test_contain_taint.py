"""The fence predicate over every input kind (closure_spec.md section 4, tools.md section 10)."""

from __future__ import annotations

from typing import Any

from rippleback.closure import InMemoryLedgerView, closure
from rippleback.contain.taint import TaintIndex, tool_event_input

INVOICE_MUTABLE = ["amount_minor", "currency", "status"]


def body(seq: int, kind: str, task: str | None, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "seq": seq,
        "ts": "2026-11-29T09:00:00Z",
        "kind": kind,
        "agent_id": None if task is None else f"agent-{task}",
        "task_id": task,
        "payload": payload,
    }


def write(seq: int, task: str, version: str, key: str, op: str = "update") -> dict[str, Any]:
    return body(
        seq,
        "write",
        task,
        {
            "version": f"version:{version}",
            "record_key": key,
            "table": key.split(":")[0],
            "op": op,
            "base_version": None,
            "value_hash": "0" * 64,
        },
    )


LOG = [
    body(1, "task_start", "w", {"task": "task:w", "config_version": "cfg1", "role": "x"}),
    write(2, "w", "vt", "invoice:INV-1"),
    body(3, "msg_send", "w", {"message": "message:mt", "to_agent": "b"}),
    body(4, "config_change", None, {"config_version": "cfg-bad", "agent_id": "c"}),
    write(5, "w", "vc", "vendor:V9", op="create"),
]
ROOTS = ["task:w", "config:cfg-bad"]


def index() -> TaintIndex:
    view = InMemoryLedgerView.from_bodies(LOG)
    return TaintIndex.build(closure(ROOTS, view), view)


def causes(kind: str, payload: dict[str, Any], task: str = "r") -> tuple[str, ...]:
    inp = tool_event_input(kind, payload, task, f"agent-{task}")
    assert inp is not None
    return index().input_causes(inp)


def query(table: str, fields: list[str], mutable: list[str], results: list[str]) -> dict[str, Any]:
    return {
        "predicate_id": "pr-1",
        "table": table,
        "predicate": {"expr": "x", "fields": fields},
        "mutable_fields": mutable,
        "result_versions": results,
    }


def test_a_key_lookup_of_a_tainted_version_is_tainted_and_a_clean_one_is_not() -> None:
    assert causes("read", {"primitive": "key_lookup", "versions": ["version:vt"]}) == (
        "version:vt",
    )
    assert causes("read", {"primitive": "key_lookup", "versions": ["version:v-2"]}) == ()


def test_a_document_read_and_a_memory_read_are_judged_like_any_read() -> None:
    doc = {"primitive": "doc_get", "versions": [], "documents": ["document:abc"]}
    assert causes("read", doc) == ()
    memory = {"primitive": "memory_get", "versions": ["version:vt"]}
    assert causes("read", memory) == ("version:vt",)


def test_a_claim_is_tainted_only_by_its_own_item() -> None:
    tainted = {"primitive": "queue_claim", "versions": [], "claimed": "message:mt", "queue": "q"}
    clean = {"primitive": "queue_claim", "versions": [], "claimed": "message:m2", "queue": "q"}
    assert causes("read", tainted) == ("message:mt",)
    assert causes("read", clean) == ()


def test_a_delivery_of_a_tainted_message_is_tainted() -> None:
    payload = {"message": "message:mt", "to_task": "task:r", "to_agent": "agent-r"}
    assert causes("msg_deliver", payload) == ("message:mt",)


def test_a_predicate_read_with_a_tainted_result_is_tainted_r4a() -> None:
    payload = query("invoice", ["vendor_id"], INVOICE_MUTABLE, ["version:vt"])
    assert causes("predicate_read", payload) == ("version:vt",)


def test_a_phantom_predicate_read_is_tainted_with_no_tainted_result_r4b() -> None:
    payload = query("invoice", ["status"], INVOICE_MUTABLE, ["version:v-2"])
    assert causes("predicate_read", payload) == ("version:vt",)


def test_an_immutable_field_query_is_clean_after_a_tainted_update_x6() -> None:
    payload = query("invoice", ["vendor_id"], INVOICE_MUTABLE, ["version:v-2"])
    assert causes("predicate_read", payload) == ()


def test_any_query_is_tainted_after_a_tainted_create_x11() -> None:
    payload = query("vendor", ["vendor_id"], ["name", "status"], [])
    assert causes("predicate_read", payload) == ("version:vc",)


def test_a_tool_result_is_tainted_through_derived_from() -> None:
    payload = {
        "call_id": "c1",
        "tool": "web.search",
        "status": "error",
        "result_hash": "0" * 64,
        "derived_from": ["version:vt", "document:abc"],
    }
    assert causes("tool_result", payload) == ("version:vt",)


def test_a_task_start_under_a_tainted_configuration_is_tainted_x9() -> None:
    bad = {"task": "task:r", "config_version": "cfg-bad", "role": "x"}
    good = {"task": "task:r", "config_version": "cfg1", "role": "x"}
    assert causes("task_start", bad) == ("config:cfg-bad",)
    assert causes("task_start", good) == ()


def test_task_causes_name_the_edge_into_c_or_the_task_root() -> None:
    idx = index()
    assert idx.task_causes("w") == ("task:w",)
    assert idx.task_causes("r") == ()
    assert idx.join("r", ["version:vt"]) and not idx.join("r", ["version:vt"])
    assert idx.task_causes("r") == ("version:vt",) and "task:r" in idx.members
