"""One tool-call script against the W05 fake gateway and the store server, on both backends.

The fake and the store server are reached over real MCP Streamable HTTP. Results are compared with
version and predicate ids renamed by first appearance. Errors are compared by code against the
fake (it carries no derived_from) and in full between the two store backends.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest

from agents._fakes import FakeGateway, FakeGatewayServer
from agents.runtime import GatewayConnection, run_finance_workload
from agents.runtime.client import GatewaySession
from harness.generators.g1 import evaluate_finance_invariants, generate
from rippleback.store import PostgresStore, Store, StoreServer
from tests.closure.schema import schema_errors
from tests.store.gatewayharness import (
    Aliases,
    StoreBackedGateway,
    raw_call,
    seed_store,
    serve,
    store_snapshot,
)
from tests.store.storehelp import BACKENDS, new_store

TOKEN = "w02c-token"
WORKLOAD = generate(7, invoices=6, vendors=3, shared_reference_fanout=2)
INV1, INV2, INV3 = "invoice:INV000001", "invoice:INV000002", "invoice:INV000003"
VENDOR1 = WORKLOAD.records[0].value["vendor_id"]
DOC1 = WORKLOAD.documents[0].doc_id


@dataclass
class Step:
    tool: str
    args: dict[str, Any]
    save: dict[str, str] = field(default_factory=dict)  # result field -> binding name


def build_script() -> list[Step]:
    def inv(status: str) -> dict[str, Any]:
        record = dict(next(r.value for r in WORKLOAD.records if r.key == INV1))
        record["status"] = status
        return record

    return [
        Step("store.get", {"key": INV1}, {"version": "v1"}),
        Step("store.get_many", {"keys": [INV1, "invoice:NOPE", INV2]}),
        Step(
            "store.query",
            {"table": "invoice", "predicate": {"op": "eq", "field": "status", "value": "received"}},
        ),
        Step(
            "store.query",
            {
                "table": "invoice",
                "predicate": {
                    "op": "and",
                    "clauses": [
                        {"field": "vendor_id", "op": "eq", "value": VENDOR1},
                        {"field": "status", "op": "ne", "value": "paid"},
                    ],
                },
            },
        ),
        Step(
            "store.write",
            {"key": INV1, "base_version": "$v1", "value": inv("matched")},
            {"version": "v2"},
        ),
        Step("store.write", {"key": INV1, "base_version": "$v1", "value": inv("approved")}),
        Step(
            "store.write",
            {"key": INV1, "base_version": "$v2", "value": {**inv("x"), "vendor_id": "VX"}},
        ),
        Step("store.write", {"key": "invoice:NOPE", "base_version": "version:x", "value": {}}),
        Step("store.get", {"key": INV1}),
        Step(
            "store.query",
            {"table": "invoice", "predicate": {"op": "eq", "field": "status", "value": "matched"}},
        ),
        Step(
            "store.create",
            {"table": "payment", "value": {"payment_id": "PAYX", "amount_minor": 5}},
            {"version": "p1"},
        ),
        Step(
            "store.create", {"table": "payment", "value": {"payment_id": "PAYX", "amount_minor": 5}}
        ),
        Step("store.delete", {"key": "payment:PAYX", "base_version": "$p1"}, {"version": "p2"}),
        Step("store.get", {"key": "payment:PAYX"}),
        Step("store.delete", {"key": "payment:PAYX", "base_version": "$p1"}),
        Step("store.query", {"table": "payment", "predicate": {}}),
        Step(
            "store.create", {"table": "payment", "value": {"payment_id": "PAYX", "amount_minor": 6}}
        ),
        Step("queue.claim", {"queue": "matcher"}),
        Step("queue.claim", {"queue": "matcher"}),
        Step("queue.claim", {"queue": "nonexistent"}),
        Step("queue.complete", {"item": "queue_item:matcher:INV000001", "outcome": "ok"}),
        Step("queue.complete", {"item": "queue_item:matcher:INV000001", "outcome": "ok"}),
        Step("queue.complete", {"item": "queue_item:matcher:INV000099", "outcome": "ok"}),
        Step("doc.get", {"doc_id": DOC1}),
        Step("doc.get", {"doc_id": "document:" + "0" * 64}),
        Step("memory.put", {"key": "note", "value": {"n": 1}}),
        Step("memory.put", {"key": "note", "value": {"n": 2}}),
        Step("memory.get", {"key": "note"}),
        Step("memory.get", {"key": "other"}),
    ]


def bind(args: Any, bindings: dict[str, str]) -> Any:
    if isinstance(args, str) and args.startswith("$"):
        return bindings[args[1:]]
    if isinstance(args, dict):
        return {k: bind(v, bindings) for k, v in args.items()}
    if isinstance(args, list):
        return [bind(v, bindings) for v in args]
    return args


async def run_script(connection: GatewayConnection) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    results: list[tuple[dict[str, Any], dict[str, Any]]] = []
    bindings: dict[str, str] = {}
    async with GatewaySession(connection) as session:
        for step in build_script():
            payload, block = await raw_call(session, step.tool, bind(step.args, bindings))
            for source, name in step.save.items():
                if source in payload:
                    bindings[name] = payload[source]
            results.append((payload, block))
    return results


def on_fake() -> list[tuple[dict[str, Any], dict[str, Any]]]:
    async def run() -> Any:
        gateway = FakeGateway()
        gateway.seed_workload(WORKLOAD)
        server = FakeGatewayServer(gateway, token=TOKEN)
        async with server.running() as url:
            return await run_script(GatewayConnection(url=url, bearer_token=TOKEN))

    return asyncio.run(run())  # type: ignore[no-any-return]


def on_store(backend: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    store = new_store(backend)
    try:
        seed_store(store, WORKLOAD)

        async def run() -> Any:
            server = StoreServer(store)
            async with serve(server.app, TOKEN) as connection:
                return await run_script(connection)

        return asyncio.run(run())  # type: ignore[no-any-return]
    finally:
        if isinstance(store, PostgresStore):
            store.close()


def comparable(payload: dict[str, Any], full: bool) -> dict[str, Any]:
    if "error" in payload and not full:
        return {"error": payload["error"]}
    return payload  # type: ignore[no-any-return]


def test_the_script_gives_the_same_results_on_the_fake_and_both_backends() -> None:
    fake = on_fake()
    memory = on_store("memory")
    steps = build_script()
    assert len(fake) == len(memory) == len(steps)
    fake_names, memory_names = Aliases(), Aliases()
    for step, (f_payload, _), (m_payload, _) in zip(steps, fake, memory, strict=True):
        assert fake_names(comparable(f_payload, False)) == memory_names(
            comparable(m_payload, False)
        ), f"{step.tool} {step.args}: fake and memory store differ"
    errors = [p["error"] for p, _ in memory if "error" in p]
    assert {"RB_CONFLICT", "RB_NOT_FOUND", "RB_INVALID"} <= set(errors)


@pytest.mark.parametrize("backend", [b for b in BACKENDS if b != "memory"])
def test_postgres_matches_the_memory_store_including_blocks_and_errors(backend: str) -> None:
    memory = on_store("memory")
    pg = on_store(backend)
    m_names, p_names = Aliases(), Aliases()
    for step, (m_payload, m_block), (p_payload, p_block) in zip(
        build_script(), memory, pg, strict=True
    ):
        assert m_names(m_payload) == p_names(p_payload), f"{step.tool}: payload differs"
        assert m_names(m_block) == p_names(p_block), f"{step.tool}: _meta.rippleback differs"


def run_workload(gateway: FakeGateway, server: FakeGatewayServer) -> Any:
    async def run() -> Any:
        async with server.running() as url:
            return await run_finance_workload(
                WORKLOAD_200, GatewayConnection(url=url, bearer_token=server.token)
            )

    return asyncio.run(run())


WORKLOAD_200 = generate(2026, invoices=200, vendors=40, shared_reference_fanout=4)


def without_queue_items(snapshot: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {table: rows for table, rows in snapshot.items() if table != "queue_item"}


@pytest.fixture(scope="module")
def fake_final_state() -> dict[str, dict[str, Any]]:
    gateway = FakeGateway()
    gateway.seed_workload(WORKLOAD_200)
    run_workload(gateway, FakeGatewayServer(gateway))
    return gateway.snapshot()


@pytest.mark.parametrize("backend", BACKENDS)
def test_four_agent_200_invoice_workload_on_the_store_server(
    backend: str, fake_final_state: dict[str, dict[str, Any]]
) -> None:
    store: Store = new_store(backend)
    try:
        seed_store(store, WORKLOAD_200)
        gateway = StoreBackedGateway(store)
        result = run_workload(gateway, FakeGatewayServer(gateway))
        assert result.task_count == 800
        snapshot = store_snapshot(store)
        assert all(item.status == "pass" for item in evaluate_finance_invariants(snapshot))
        assert all(
            record["status"] == "paid"
            for key, record in snapshot["invoice"].items()
            if key.startswith("invoice:")
        )
        assert len(gateway.effects()) == 600
        # The fake and the store end in the same business state.
        assert without_queue_items(snapshot) == without_queue_items(fake_final_state)

        # The events the store handed to the "gateway" are schema-valid, in order, and never
        # name a version before it is written (D00-56).
        events = [
            {"seq": n, "ts": "2026-11-29T00:00:00Z", "agent_id": "a", "task_id": "t", **e}
            for n, e in enumerate(gateway.store_events, 1)
        ]
        assert len(events) > 3000
        assert schema_errors(events)[:3] == []
        written = {e["payload"]["version"]: e["seq"] for e in events if e["kind"] == "write"}
        for e in events:
            named = e["payload"].get("versions", []) + e["payload"].get("result_versions", [])
            assert all(v not in written or written[v] < e["seq"] for v in named), e
        assert {"read", "write"} <= {e["kind"] for e in events}
    finally:
        if isinstance(store, PostgresStore):
            store.close()
