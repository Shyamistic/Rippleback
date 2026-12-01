"""The fence's taint computation against the closure engine, on every closure vector (D00-58).

The fence judges an input that arrives after the whole log (it comes from a call about to run).
The engine reads the same input as an event at the end of the log. So for each vector the test
appends a fresh task whose one event is a copy of each input kind the vector shows, plus a phantom
and a membership predicate read on every table, and asks both: is the new task in C (engine), and
does the fence predicate name a cause (`TaintIndex.input_causes`)? They must agree on all of them,
including X19 to X21, the vectors of revision 2.2.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from rippleback.closure import InMemoryLedgerView, closure
from rippleback.contain.taint import TaintIndex, tool_event_input
from tests.closure.schema import closure_examples

EXAMPLES = closure_examples()
INPUT_KINDS = ("read", "predicate_read", "msg_deliver", "tool_result", "task_start")
PROBE = "zz_probe"


def probes(example: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(kind, payload) of every input the probe task may take."""
    found: list[tuple[str, dict[str, Any]]] = []
    tables = {site["table"] for site in example.get("versions", ())}
    for body in example["log"]:
        if body["kind"] in INPUT_KINDS:
            found.append((body["kind"], copy.deepcopy(body["payload"])))
        if body["kind"] == "write":
            tables.add(body["payload"]["table"])
        if body["kind"] == "predicate_read":
            tables.add(body["payload"]["table"])
    for table in sorted(tables):
        for fields in (["f"], ["g"], []):
            found.append(
                (
                    "predicate_read",
                    {
                        "predicate_id": f"probe-{table}-{''.join(fields)}",
                        "table": table,
                        "predicate": {"expr": "", "fields": fields},
                        "mutable_fields": ["f"],
                        "result_versions": [],
                    },
                )
            )
    return found


def as_probe(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload with every reference to a task rewritten to the probe task."""
    out = copy.deepcopy(payload)
    if kind == "task_start":
        out["task"] = f"task:{PROBE}"
    if kind == "msg_deliver":
        out["to_task"], out["to_agent"] = f"task:{PROBE}", f"agent-{PROBE}"
    return out


def probe_body(seq: int, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "seq": seq,
        "ts": "2026-01-01T00:00:00Z",
        "agent_id": f"agent-{PROBE}",
        "task_id": PROBE,
        "kind": kind,
        "payload": payload,
    }


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_the_fence_taint_agrees_with_the_closure_on_every_input_of_the_vector(
    example: dict[str, Any],
) -> None:
    versions = example.get("versions", ())
    view = InMemoryLedgerView.from_bodies(example["log"], versions=versions)
    index = TaintIndex.build(closure(example["roots"], view), view)
    last = max(body["seq"] for body in example["log"])
    disagreements: list[str] = []
    checked = 0
    for kind, payload in probes(example):
        payload = as_probe(kind, payload)
        extended = [*example["log"], probe_body(last + 1, kind, payload)]
        engine = f"task:{PROBE}" in closure(
            example["roots"], InMemoryLedgerView.from_bodies(extended, versions=versions)
        )
        inp = tool_event_input(kind, payload, PROBE, f"agent-{PROBE}")
        assert inp is not None
        fence = bool(index.input_causes(inp))
        checked += 1
        if engine != fence:
            disagreements.append(f"{kind} {payload}: engine {engine}, fence {fence}")
    assert checked > 0
    assert disagreements == []


def test_a_clean_tombstone_committed_after_the_install_supersedes_like_one_before_it() -> None:
    """`TaintIndex.supersede` (the after-append path) gives what a rebuild over the longer log
    gives, which is what the engine says about a read after that log."""
    example = next(e for e in EXAMPLES if e["id"].startswith("X19"))
    versions = example.get("versions", ())
    key = versions[0]["record_key"]
    before = [body for body in example["log"] if body["kind"] != "write"]  # no tombstone yet
    scan = {
        "predicate_id": "p-scan",
        "table": "B0",
        "predicate": {"expr": "", "fields": []},
        "mutable_fields": [],
        "result_versions": [],
    }
    inp = tool_event_input("predicate_read", scan, PROBE, f"agent-{PROBE}")
    assert inp is not None

    def index_over(log: list[dict[str, Any]]) -> TaintIndex:
        view = InMemoryLedgerView.from_bodies(log, versions=versions)
        return TaintIndex.build(closure(example["roots"], view), view)

    early = index_over(before)
    assert early.input_causes(inp) == ("version:v1",)  # nothing supersedes the root yet
    early.supersede(key)
    assert early.input_causes(inp) == ()
    assert index_over(example["log"]).input_causes(inp) == ()  # a rebuild over the longer log
    assert "version:v1" in early.members  # supersession changes what taints, not C


def test_the_clean_tombstone_vectors_are_not_vacuous() -> None:
    """Revision 2.2 on a read after the log: clean for X19 and X21, still tainted for X20."""
    by_id = {e["id"].split("_", 1)[0]: e for e in EXAMPLES}

    def fenced(vector: str, kind: str, payload: dict[str, Any]) -> bool:
        example = by_id[vector]
        view = InMemoryLedgerView.from_bodies(example["log"], versions=example.get("versions", ()))
        index = TaintIndex.build(closure(example["roots"], view), view)
        inp = tool_event_input(kind, payload, PROBE, f"agent-{PROBE}")
        assert inp is not None
        return bool(index.input_causes(inp))

    scan = {
        "predicate_id": "p-scan",
        "table": "B0",
        "predicate": {"expr": "", "fields": []},
        "mutable_fields": [],
        "result_versions": [],
    }
    # X19: a clean tombstone of the root's key came before the read, so the root is no witness.
    assert not fenced("X19", "predicate_read", scan)
    # X20: the tombstone is itself tainted (its task started under the bad config), so it stays one.
    assert fenced("X20", "predicate_read", scan)
    # X21: the one tombstone before the read is of another key, but the tombstone of the root's key
    # came before this read, which comes after the whole log, so the root is superseded again.
    assert not fenced("X21", "predicate_read", scan)
