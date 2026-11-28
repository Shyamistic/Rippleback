"""Host the W05 fake gateway inside the ops process, on loopback only.

The slice's agents reach it exactly as W05 designed: Streamable HTTP MCP with one URL and one
bearer token, a fresh session per task. The token is minted per process and the server binds
127.0.0.1 on a free port, so nothing outside the ops process can call it. A thin ASGI wrapper
reads the MCP protocol revision of each request and times each tool call for the health view.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from starlette.types import Receive, Scope, Send

from agents._fakes import FakeGatewayServer
from agents.runtime import GatewayConnection

from ..serving import serve_embedded
from .recorder import RecordingGateway

_VERSION_HEADER = b"mcp-protocol-version"


class _Probe:
    def __init__(self, app: Callable[..., Awaitable[None]], gateway: RecordingGateway) -> None:
        self._app = app
        self._gateway = gateway

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        version = headers.get(_VERSION_HEADER)
        self._gateway.protocol_version = version.decode("latin-1") if version else None
        before = len(self._gateway.call_log)
        started = time.perf_counter()
        try:
            await self._app(scope, receive, send)
        finally:
            if len(self._gateway.call_log) != before:
                elapsed = (time.perf_counter() - started) * 1000.0
                self._gateway.log.latency_ms.append(elapsed)


class SliceHost:
    """The fake gateway served on loopback for the slice's agents."""

    def __init__(self, gateway: RecordingGateway) -> None:
        self.gateway = gateway
        self._token = secrets.token_urlsafe(24)
        self._server = FakeGatewayServer(gateway, token=self._token)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[GatewayConnection]:
        app = _Probe(self._server.app, self.gateway)
        async with serve_embedded(app) as base:
            yield GatewayConnection(url=f"{base}/mcp", bearer_token=self._token)
