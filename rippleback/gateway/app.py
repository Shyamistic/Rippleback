"""Assembly: settings plus dependencies in, a running gateway with two listeners out.

`Gateway.asgi` serves both listeners from one process and routes by the local port a request
arrived on, so a request to the agent port can never reach a control route and the reverse.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import anyio
from starlette.types import Receive, Scope, Send

from ..ledger import InMemoryLedger
from ._fakes import FakeDocumentStore
from .agent_api import AgentAPI
from .config import GatewaySettings
from .control_api import ControlAPI
from .core import GatewayCore
from .events import DocumentStore, LedgerWriter
from .mcp_server import build_mcp_server, build_session_manager
from .net import NetPolicy
from .policy import PolicyHook
from .registry import ToolRegistry
from .sources import Clock, IdSource, SystemClock
from .tokens import TokenService, load_signing_key
from .upstream import TransportFactory, UpstreamPool

logger = logging.getLogger(__name__)


@dataclass
class Gateway:
    settings: GatewaySettings
    core: GatewayCore
    agent_api: AgentAPI
    control_api: ControlAPI
    _started: list[bool] = field(default_factory=list)
    background: list[Callable[[], Coroutine[Any, Any, None]]] = field(default_factory=list)
    """Loops that run while the gateway serves (the effect release loop)."""

    @asynccontextmanager
    async def running(self) -> AsyncIterator[Gateway]:
        async with self.core.running(), self.agent_api.manager.run():
            logger.info(
                "gateway ready",
                extra={"gateway_id": self.settings.gateway_id, "seed": self.settings.seed},
            )
            tasks = [asyncio.create_task(factory()) for factory in self.background]
            try:
                async with anyio.create_task_group() as sweeper:
                    sweeper.start_soon(self._sweep_implicit)
                    try:
                        yield self
                    finally:
                        sweeper.cancel_scope.cancel()
                with anyio.CancelScope(shield=True):
                    await self.core.implicit.close()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _sweep_implicit(self) -> None:
        """End implicit-task sessions whose token expired or that went idle (implicit.py)."""
        while True:
            await anyio.sleep(min(5.0, max(0.5, self.core.implicit.idle_seconds / 4)))
            await self.core.implicit.sweep()

    async def asgi(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        server = scope.get("server")
        if server is not None and server[1] == self.settings.control_port:
            await self.control_api(scope, receive, send)
        else:
            await self.agent_api(scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        message = await receive()
        assert message["type"] == "lifespan.startup"
        try:
            async with self.running():
                await send({"type": "lifespan.startup.complete"})
                message = await receive()
        except Exception as exc:  # report any startup failure to the server, then stop
            await send({"type": "lifespan.startup.failed", "message": str(exc)})
            raise
        await send({"type": "lifespan.shutdown.complete"})


def build_gateway(
    settings: GatewaySettings,
    *,
    ledger: LedgerWriter | None = None,
    documents: DocumentStore | None = None,
    clock: Clock | None = None,
    policy: PolicyHook | None = None,
    transport_factory: TransportFactory | None = None,
) -> Gateway:
    """Wire a gateway. Without a ledger it runs on W01's in-memory ledger (I01 wires Postgres)."""
    clock = clock or SystemClock()
    ids = IdSource(settings.seed)
    key, generated = load_signing_key(settings.signing_key)
    if generated:
        logger.warning("RB_SIGNING_KEY is not set: tokens die with this process")
    if ledger is None:
        logger.warning("no ledger configured: events are kept in memory only")
    tokens = TokenService(audience=settings.gateway_id, signing_key=key, clock=clock, ids=ids)
    core = GatewayCore(
        gateway_id=settings.gateway_id,
        tokens=tokens,
        registry=ToolRegistry(),
        upstreams=UpstreamPool(settings.upstreams, transport_factory),
        ledger=ledger if ledger is not None else InMemoryLedger(),
        documents=documents if documents is not None else FakeDocumentStore(),
        clock=clock,
        ids=ids,
        policy=policy,
    )
    core.implicit.idle_seconds = settings.implicit_idle_seconds
    net = NetPolicy(settings.trusted_proxies, settings.allowed_origins, settings.resolve_sources)
    manager = build_session_manager(build_mcp_server(core))
    return Gateway(
        settings,
        core,
        AgentAPI(core, manager, net),
        ControlAPI(core, net, settings.control_token),
    )
