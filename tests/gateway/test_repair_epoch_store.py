"""An agent cannot open a repair-epoch task, so it cannot use the store's repair tools (D00-59).

The path is the real one: the agent listener issues the task, the gateway core runs the call
through its policy chain, and the real store (in memory) sits behind it. A control run shows the
same calls succeed for a repair task, so the refusal is the rule and not a missing tool.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx2
from gateway_support import AGENT_BASE, CONTROL_TOKEN, SEED_KEY, SOURCE

from rippleback.gateway._fakes import FakeDocumentStore, FakeLedger, ManualClock
from rippleback.gateway.app import Gateway, build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.gateway.repair_role import REPAIR_ROLE, REPAIR_TOOLS
from rippleback.gateway.tokens import AgentIdentity
from rippleback.gateway.upstream import UpstreamConfig
from rippleback.store import Store, StoreServer

KEY = "invoice:INV-1"


@asynccontextmanager
async def real_store_gateway() -> AsyncIterator[tuple[Gateway, Store]]:
    store = Store()
    store.create_with_key("invoice", KEY, {"invoice_number": "INV-1", "status": "received"})
    server = StoreServer(store)
    settings = GatewaySettings(
        gateway_id="rb-gw-test",
        control_token=CONTROL_TOKEN,
        signing_key=SEED_KEY,
        seed="test",
        upstreams=(UpstreamConfig(name="store", url="http://store/mcp", trusted=True),),
    )
    gateway = build_gateway(
        settings,
        ledger=FakeLedger(),
        documents=FakeDocumentStore(),
        clock=ManualClock(),
        transport_factory=lambda config: httpx2.ASGITransport(app=server.app),
    )
    async with server.running(), gateway.running():
        yield gateway, store


def listener(gateway: Gateway, token: str, *, control: bool = False) -> httpx2.AsyncClient:
    base = "http://gateway:8081" if control else AGENT_BASE
    transport = httpx2.ASGITransport(app=gateway.asgi, client=SOURCE)
    return httpx2.AsyncClient(
        transport=transport, base_url=base, headers={"Authorization": f"Bearer {token}"}
    )


async def agent_task(gateway: Gateway, body: dict[str, Any]) -> tuple[AgentIdentity, int]:
    """Mint an agent token as the control plane does, then start a task with `body` on the
    agent listener. Returns the identity of the task token and the epoch the gateway recorded."""
    async with listener(gateway, CONTROL_TOKEN, control=True) as control:
        minted = await control.post(
            "/control/v1/tokens",
            json={"agent_id": "matcher-1", "role": "matcher", "ttl_seconds": 900},
        )
    assert minted.status_code == 201, minted.text
    async with listener(gateway, str(minted.json()["token"])) as http:
        started = await http.post("/agents/matcher-1/tasks", json=body)
    assert started.status_code == 201, started.text
    me = gateway.core.tokens.verify(str(started.json()["token"]), declared_agent="matcher-1")
    return me, int(started.json()["epoch"])


def text_of(result: Any) -> str:
    return json.dumps(result.structured_content)


def test_an_agent_cannot_open_a_repair_epoch_task_and_so_cannot_use_the_repair_tools() -> None:
    async def run() -> None:
        async with real_store_gateway() as (gateway, store):
            core = gateway.core
            claims = {"epoch": 1, "role": REPAIR_ROLE, "redo_of": "task:t_1", "repair": True}
            me, epoch = await agent_task(gateway, claims)
            assert epoch == 0  # the body's epoch and role were not read
            version = store.live_version(KEY)
            calls = {
                "store.restore": {"key": KEY, "base_version": version, "source_version": version},
                "store.get_many_as_of": {"versions": {KEY: version}},
                "store.query_as_of": {
                    "table": "invoice",
                    "predicate": {},
                    "versions": {KEY: version},
                },
            }
            assert set(calls) == REPAIR_TOOLS
            spoof = {"rippleback": {"role": REPAIR_ROLE, "epoch": 1}}
            for tool, arguments in calls.items():
                result = await core.call_tool(
                    me, tool, arguments, protocol_version="2026-07-28", request_meta=spoof
                )
                assert result.is_error and "RB_DENIED" in text_of(result), tool
            assert store.live_version(KEY) == version  # nothing was restored
            # Control: a task the gateway itself opens in repair epoch 1 may use the same tools.
            grant = await core.start_task("rb-repair", REPAIR_ROLE, epoch=1)
            assert grant is not None
            repair = core.tokens.verify(grant.token, declared_agent="rb-repair")
            for tool, arguments in calls.items():
                if tool != "store.restore":
                    ok = await core.call_tool(
                        repair, tool, arguments, protocol_version="2026-07-28"
                    )
                    assert not ok.is_error, (tool, text_of(ok))

    anyio.run(run)
