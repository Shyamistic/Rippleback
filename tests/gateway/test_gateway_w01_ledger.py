"""The gateway on W01's ledger: the LedgerWriter port is W01's append interface, unchanged."""

from __future__ import annotations

import anyio
import httpx2
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.gateway._fake_store import FakeStoreServer
from rippleback.gateway._fakes import FakeDocumentStore, ManualClock
from rippleback.gateway.app import build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.gateway.core import GatewayCore
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.schema import event_errors
from rippleback.gateway.sources import IdSource
from rippleback.gateway.tokens import TokenService
from rippleback.gateway.upstream import UpstreamConfig, UpstreamPool
from rippleback.ledger import InMemoryLedger


def test_calls_and_admin_acts_append_to_w01s_ledger_and_its_chain_verifies() -> None:
    store = FakeStoreServer()

    async def run() -> None:
        async with store.running():
            clock, ids = ManualClock(), IdSource("w01")
            ledger = InMemoryLedger()
            pool = UpstreamPool(
                [UpstreamConfig(name="store", url="http://store/mcp", trusted=True)],
                lambda _: httpx2.ASGITransport(app=store.app),
            )
            core = GatewayCore(
                gateway_id="rb-gw-w01",
                tokens=TokenService(
                    audience="rb-gw-w01",
                    signing_key=Ed25519PrivateKey.generate(),
                    clock=clock,
                    ids=ids,
                ),
                registry=ToolRegistry(),
                upstreams=pool,
                ledger=ledger,
                documents=FakeDocumentStore(),
                clock=clock,
                ids=ids,
            )
            async with core.running():
                grant = await core.start_task("matcher-1", "matcher", epoch=1)
                assert grant is not None
                me = core.tokens.verify(grant.token, declared_agent="matcher-1")
                result = await core.call_tool(
                    me, "store.get", {"key": "invoice:INV-1"}, protocol_version="2026-07-28"
                )
                assert not result.is_error
                await core.approvals.record("inc-1", approved_by="op", damage_set_hash="e" * 64)
                await core.end_task(me, "ok")
            report = ledger.verify_chain()
            assert report.valid and report.events_checked == len(ledger) == 6
            events = ledger.events()
            assert [e["kind"] for e in events] == [
                "task_start",
                "tool_call",
                "read",
                "tool_result",
                "approval",
                "task_end",
            ]
            assert events[0]["epoch"] == 1
            for event in events:
                assert event_errors(event) == [], event

    anyio.run(run)


def test_build_gateway_defaults_to_w01s_in_memory_ledger() -> None:
    gateway = build_gateway(GatewaySettings())
    assert isinstance(gateway.core.ledger, InMemoryLedger)
