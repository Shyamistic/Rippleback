"""The stack on loopback in one process: the real gateway, store server and effect server over HTTP.

Used by the tests and for quick runs without Docker. It is the same code the containers run
(`rippleback.gateway.wiring`, `rippleback.store`, `rippleback.effects`), reached over real MCP
HTTP, but with no network boundary and, without a DSN, with an in-memory store and ledger.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import uvicorn

from harness.stack.seed import DEFAULT_SEED, build_workload, seed_store
from rippleback.effects import MockBank, Outbox
from rippleback.effects.server import EffectsServer
from rippleback.gateway.app import Gateway, build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.gateway.upstream import UpstreamConfig
from rippleback.gateway.wiring import build_from_settings, build_monitor
from rippleback.monitor import SeenRecord
from rippleback.store import PostgresStore, Store, StoreServer

ASGI = Callable[..., Awaitable[None]]


@dataclass
class LocalStack:
    gateway: Gateway
    agent_url: str
    store: Store
    outbox: Outbox

    def agent_token(self, agent_id: str, role: str) -> str:
        return self.gateway.core.issue_agent_token(agent_id, role).token


@asynccontextmanager
async def _serve(app: ASGI) -> AsyncIterator[int]:
    config = uvicorn.Config(
        app,
        interface="asgi3",
        http="h11",  # httptools crashes intermittently on Windows (access violation)
        host="127.0.0.1",
        port=0,
        log_level="error",
        lifespan="on",
        access_log=False,
        proxy_headers=False,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(1000):
            if server.started and server.servers:
                break
            await asyncio.sleep(0.01)
        if not server.started or not server.servers:
            raise RuntimeError("server did not start")
        yield int(server.servers[0].sockets[0].getsockname()[1])
    finally:
        server.should_exit = True
        await task


@asynccontextmanager
async def _serve_in_thread(app: ASGI) -> AsyncIterator[int]:
    """Serve `app` from its own thread and event loop.

    The repair service calls the effect server's admin routes with blocking HTTP, as it does from
    its own container in the stack. In one event loop that call would wait for a server the
    blocked loop cannot run.
    """
    config = uvicorn.Config(
        app,
        interface="asgi3",
        http="h11",
        host="127.0.0.1",
        port=0,
        log_level="error",
        lifespan="on",
        access_log=False,
        proxy_headers=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()
    for _ in range(1000):
        if server.started and server.servers:
            break
        await asyncio.sleep(0.01)
    if not server.started or not server.servers:
        raise RuntimeError("server did not start")
    try:
        yield int(server.servers[0].sockets[0].getsockname()[1])
    finally:
        server.should_exit = True
        await asyncio.get_running_loop().run_in_executor(None, thread.join, 10)


@asynccontextmanager
async def local_stack(
    *,
    dsn: str | None = None,
    seed: int = DEFAULT_SEED,
    invoices: int = 20,
    seed_data: bool = True,
    outbox_db: str = ":memory:",
    repair: bool = False,
) -> AsyncIterator[LocalStack]:
    """Seed a store, serve it with the effect server, and serve a gateway in front of both.

    `seed_data=False` serves a database that already holds a run (a fork of the real stack's
    PostgreSQL); `outbox_db` is then a copy of the effect server's outbox, so effect ids go on
    from where the real stack was. `repair=True` attaches the repair service, which reaches the
    in-process effect server through its admin routes, as it does in the containers.
    """
    workload = build_workload(seed, invoices)
    store: Store = PostgresStore(dsn) if dsn else Store()
    if seed_data:
        seed_store(store, workload, seed)
    bank = MockBank()
    outbox = Outbox(outbox_db, bank=bank)
    gateway_ledger: Any = None
    effects = EffectsServer(outbox)
    try:
        async with AsyncExitStack() as stack:
            store_port = await stack.enter_async_context(_serve(StoreServer(store).app))
            effects_port = await stack.enter_async_context(
                (_serve_in_thread if repair else _serve)(effects.app)
            )
            upstreams = (
                UpstreamConfig("store", f"http://127.0.0.1:{store_port}/mcp", True),
                UpstreamConfig("effects", f"http://127.0.0.1:{effects_port}/mcp", True),
            )
            settings = GatewaySettings(
                gateway_id="rb-gw-local",
                upstreams=upstreams,
                pg_dsn=dsn,
                workload_seed=seed,
                effects_url=f"http://127.0.0.1:{effects_port}" if repair else None,
            )
            if dsn:
                gateway = build_from_settings(settings)
            else:
                monitor = build_monitor(None, seed)
                monitor.prime(
                    SeenRecord(r.key, r.table, dict(r.value), None)
                    for r in workload.records
                    if r.table
                    in ("vendor", "vendor_bank_account", "purchase_order", "goods_receipt")
                )
                gateway = build_gateway(settings, policy=monitor)
            gateway_ledger = gateway.core.ledger if dsn else None
            gateway_port = await stack.enter_async_context(_serve(gateway.asgi))
            yield LocalStack(gateway, f"http://127.0.0.1:{gateway_port}", store, outbox)
    finally:
        outbox.close()
        bank.close()
        if dsn and gateway_ledger is not None:
            gateway_ledger.close()
        if isinstance(store, PostgresStore):
            store.close()


async def run_invoices(stack: LocalStack, invoices: int) -> list[dict[str, Any]]:
    """Run each invoice through the four agents in order, one task per agent per invoice."""
    from agents.runtime.gateway_tasks import TaskRuntime
    from agents.worker import AGENTS

    runtimes = {
        role: (TaskRuntime(stack.agent_url, role, role, stack.agent_token(role, role)), cls())
        for role, cls in AGENTS.items()
    }
    results: list[dict[str, Any]] = []
    for _ in range(invoices):
        for role, (runtime, agent) in runtimes.items():
            execution = await runtime.run(agent)
            results.append({"role": role, "task_id": execution.task_id, **execution.result})
    return results
