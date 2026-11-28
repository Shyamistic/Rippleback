"""The store, on both backends, behind the real GatewayCore (W03 hand-off: A4, D00-43, tools.md 2).

Every tools.md store tool must succeed through the gateway, errors must arrive as isError results
that carry derived_from, and the store must not write to a ledger of its own.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anyio
import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.gateway._fakes import FakeDocumentStore, FakeLedger, ManualClock
from rippleback.gateway.core import GatewayCore
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.schema import event_errors
from rippleback.gateway.sources import IdSource
from rippleback.gateway.tokens import AgentIdentity, TokenService
from rippleback.gateway.upstream import UpstreamConfig, UpstreamPool
from rippleback.store import PostgresStore, Store, StoreServer
from tests.store.storehelp import BACKENDS, DSN, new_store

V = "2026-07-28"
SHA = "ab" * 32


@dataclass
class Rig:
    core: GatewayCore
    ledger: FakeLedger
    store: Store

    async def call(self, me: AgentIdentity, name: str, **arguments: Any) -> Any:
        return await self.core.call_tool(me, name, arguments, protocol_version=V)


@asynccontextmanager
async def store_rig(backend: str) -> AsyncIterator[Rig]:
    store = new_store(backend)
    store.create_with_key(
        "invoice",
        "invoice:INV-1",
        {"invoice_number": "INV-1", "vendor_id": "V1", "status": "received"},
    )
    store.create_with_key(
        "invoice",
        "invoice:INV-2",
        {"invoice_number": "INV-2", "vendor_id": "V1", "status": "approved"},
    )
    store.seed_queue("matcher", [{"item_id": "qi-1"}, {"item_id": "qi-2"}])
    store.put_document("document:" + SHA, {"text": "hello"})
    server = StoreServer(store)
    seeded_events = len(store.ledger.events())  # type: ignore[attr-defined]
    try:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(server.running())
            pool = UpstreamPool(
                [UpstreamConfig(name="store", url="http://store:8090/mcp", trusted=True)],
                lambda config: httpx2.ASGITransport(app=server.app),
            )
            clock, ids = ManualClock(), IdSource("test")
            tokens = TokenService(
                audience="rb-gw-test",
                signing_key=Ed25519PrivateKey.generate(),
                clock=clock,
                ids=ids,
            )
            ledger = FakeLedger()
            core = GatewayCore(
                gateway_id="rb-gw-test",
                tokens=tokens,
                registry=ToolRegistry(),
                upstreams=pool,
                ledger=ledger,
                documents=FakeDocumentStore(),
                clock=clock,
                ids=ids,
            )
            async with core.running():
                rig = Rig(core, ledger, store)
                yield rig
                # A4: the store wrote no event of its own while serving MCP.
                assert len(store.ledger.events()) == seeded_events  # type: ignore[attr-defined]
    finally:
        if isinstance(store, PostgresStore):
            store.close()


async def open_task(r: Rig) -> AgentIdentity:
    grant = await r.core.start_task("matcher-1", "matcher")
    assert grant is not None
    return r.core.tokens.verify(grant.token, declared_agent="matcher-1")


def body(result: Any) -> dict[str, Any]:
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def forward_references(events: list[dict[str, Any]]) -> list[str]:
    """D00-56. A version no event of this log writes was seeded before the log (D00-40)."""
    written = {e["payload"]["version"]: e["seq"] for e in events if e["kind"] == "write"}
    problems = []
    for e in events:
        named = e["payload"].get("versions", []) + e["payload"].get("result_versions", [])
        problems += [
            f"seq {e['seq']} names {v}" for v in named if v in written and written[v] >= e["seq"]
        ]
    return problems


@pytest.mark.parametrize("backend", BACKENDS)
def test_every_store_tool_succeeds_behind_the_gateway(backend: str) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            got = await r.call(me, "store.get", key="invoice:INV-1")
            assert not got.is_error and body(got)["record"]["status"] == "received"
            version = body(got)["version"]

            many = await r.call(me, "store.get_many", keys=["invoice:INV-1", "invoice:NOPE"])
            assert not many.is_error and len(body(many)["records"]) == 1

            query = await r.call(
                me,
                "store.query",
                table="invoice",
                predicate={"op": "eq", "field": "status", "value": "approved"},
            )
            assert not query.is_error
            assert [x["key"] for x in body(query)["records"]] == ["invoice:INV-2"]

            record = {**body(got)["record"], "status": "matched"}
            wrote = await r.call(
                me, "store.write", key="invoice:INV-1", base_version=version, value=record
            )
            assert not wrote.is_error
            new_version = body(wrote)["version"]

            created = await r.call(
                me,
                "store.create",
                table="payment",
                value={"payment_id": "PAY-1", "amount_minor": 5},
            )
            assert not created.is_error and body(created)["key"] == "payment:PAY-1"
            deleted = await r.call(
                me, "store.delete", key="payment:PAY-1", base_version=body(created)["version"]
            )
            assert not deleted.is_error

            claim = await r.call(me, "queue.claim", queue="matcher")
            assert not claim.is_error and body(claim)["item"]["item_id"] == "qi-1"
            done = await r.call(me, "queue.complete", item="qi-1", outcome="matched")
            assert not done.is_error and body(done)["ok"] is True

            doc = await r.call(me, "doc.get", doc_id="document:" + SHA)
            assert not doc.is_error and body(doc)["document"] == {"text": "hello"}
            put = await r.call(me, "memory.put", key="note", value={"n": 1})
            assert not put.is_error
            memory = await r.call(me, "memory.get", key="note")
            assert not memory.is_error and body(memory)["record"]["value"] == {"n": 1}

            # The agent never sees the Rippleback block, and the live version moved on.
            assert "_meta" not in body(got) and (got.meta or {}).get("rippleback") is None
            assert new_version != version
            kinds = [e["kind"] for e in r.ledger.events()]
            for kind in ("read", "predicate_read", "write", "tool_result"):
                assert kind in kinds
            for event in r.ledger.events():
                assert event_errors(event) == [], event
            assert forward_references(r.ledger.events()) == []
            assert r.ledger.verify()

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_store_errors_arrive_as_is_error_results_with_derived_from(backend: str) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            got = await r.call(me, "store.get", key="invoice:INV-1")
            live = body(got)["version"]

            stale = await r.call(
                me,
                "store.write",
                key="invoice:INV-1",
                base_version="version:old",
                value=body(got)["record"],
            )
            assert stale.is_error and body(stale)["error"] == "RB_CONFLICT"
            assert r.ledger.events()[-1]["payload"]["derived_from"] == [live]

            missing = await r.call(me, "store.get", key="invoice:NONE")
            assert missing.is_error and body(missing)["error"] == "RB_NOT_FOUND"
            assert r.ledger.events()[-1]["payload"]["derived_from"] == []
            assert r.ledger.events()[-2]["payload"]["record_keys"] == ["invoice:NONE"]

            invalid = await r.call(
                me,
                "store.write",
                key="invoice:INV-1",
                base_version=live,
                value={**body(got)["record"], "vendor_id": "V9"},
            )
            assert invalid.is_error and body(invalid)["error"] == "RB_INVALID"

            await r.call(me, "queue.claim", queue="matcher")
            await r.call(me, "queue.claim", queue="matcher")
            empty = await r.call(me, "queue.claim", queue="matcher")
            assert empty.is_error and body(empty)["error"] == "RB_NOT_FOUND"

            tomb = await r.call(
                me, "store.delete", key="invoice:INV-2", base_version=live
            )  # wrong base: conflict
            assert tomb.is_error and body(tomb)["error"] == "RB_CONFLICT"
            for event in r.ledger.events():
                assert event_errors(event) == [], event
            assert r.ledger.verify()

    anyio.run(run)


def test_store_server_allows_its_service_name_and_a_configured_host_list() -> None:
    """No 421 for `store:8090`; with allowed_hosts set the check is on for exactly those hosts."""

    async def run() -> None:
        for allowed, host, refused in ((None, "store:8090", False), (["store:8090"], "evil", True)):
            server = StoreServer(Store(), allowed_hosts=allowed)
            async with server.running():
                transport = httpx2.ASGITransport(app=server.app)
                async with httpx2.AsyncClient(transport=transport) as client:
                    response = await client.post(
                        f"http://{host}/mcp",
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                        headers={
                            "accept": "application/json, text/event-stream",
                            "mcp-protocol-version": V,
                            "mcp-method": "tools/list",
                        },
                    )
                    assert (response.status_code == 421) is refused, response.text

    anyio.run(run)


def test_dsn_is_only_needed_for_the_pg_parametrization() -> None:
    assert DSN is None or DSN.startswith("postgres")
