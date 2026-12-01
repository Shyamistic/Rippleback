"""MCP clients from the gateway to tool servers (plan sections 3.1 and 3.2).

One `mcp.Client` per tool server, opened once and kept for the gateway's lifetime. The gateway
authenticates with its own credential for that server; an agent's token is never forwarded
(contracts/tools.md section 1). Trusted servers receive the caller's identity in the request's
`_meta.rippleback`, which a Rippleback tool server needs for per-task queue claims and per-agent
memory; untrusted servers receive nothing about the caller.

Each client lives in its own owner task inside the pool's task group, because the SDK's clients
hold task groups that must be entered and exited on one task. Transport failures are turned into
HTTP 503 responses before they reach the SDK, so an unreachable tool server fails one call with
RB_UPSTREAM_UNAVAILABLE instead of tearing the client down.

When the connection speaks 2026-07-28, `tools/call` goes out as one POST through
`ModernCaller` on the same HTTP client (modern_call.py); listing and older revisions use the SDK.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast

import anyio
import httpx2
import mcp_types as types
from anyio.abc import TaskGroup, TaskStatus
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.inbound import x_mcp_header_map
from mcp_types import (
    CONNECTION_CLOSED,
    HEADER_MISMATCH,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    RequestParamsMeta,
)
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import ValidationError

from .errors import ErrorCode
from .modern_call import ModernCaller, NoResponse
from .registry import ToolRegistry

logger = logging.getLogger(__name__)

TransportFactory = Callable[["UpstreamConfig"], httpx2.AsyncBaseTransport]
_LIST_PAGE_CAP = 100


@dataclass(frozen=True, slots=True)
class UpstreamConfig:
    name: str
    url: str
    trusted: bool
    mode: str = "2026-07-28"
    """`2026-07-28` (stateless, no probe), `auto` (probe, fall back) or `legacy` (handshake)."""
    bearer_token: str | None = None
    timeout_seconds: float = 30.0


class UpstreamError(Exception):
    """A call did not get an answer from the tool server, or the answer was not usable."""

    def __init__(self, message: str, code: ErrorCode = ErrorCode.UPSTREAM_UNAVAILABLE) -> None:
        super().__init__(message)
        self.code = code


class _SafeTransport(httpx2.AsyncBaseTransport):
    """Answer transport errors with a 503 JSON-RPC error body instead of raising."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        try:
            return await self._inner.handle_async_request(request)
        except httpx2.TransportError as exc:
            body = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": CONNECTION_CLOSED, "message": f"tool server unreachable: {exc}"},
            }
            return httpx2.Response(503, json=body, request=request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def _default_transport(_: UpstreamConfig) -> httpx2.AsyncBaseTransport:
    return httpx2.AsyncHTTPTransport(retries=0)


# The SDK reports a failed connect as MCPError, or as an ExceptionGroup around one when its own
# task group unwinds. Both are Exceptions; cancellation is not, and is never caught here.
_ERRORS = (Exception,)


def _rpc_error(name: str, error: object) -> UpstreamError:
    code = error.get("code") if isinstance(error, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    mapped = ErrorCode.INVALID if code in (INVALID_PARAMS, METHOD_NOT_FOUND) else None
    return UpstreamError(f"{name}: {message or 'error'}", mapped or ErrorCode.UPSTREAM_UNAVAILABLE)


class Upstream:
    def __init__(self, config: UpstreamConfig, transport_factory: TransportFactory | None) -> None:
        self.config = config
        self._factory = transport_factory or _default_transport
        self._client: Client | None = None
        self._modern: ModernCaller | None = None
        self._header_maps: dict[str, dict[tuple[str, ...], str]] = {}
        self._stop: anyio.Event | None = None
        self.connected = False
        self.last_error: str | None = None

    async def start(self, group: TaskGroup) -> list[types.Tool]:
        """Open the client if needed and return the server's complete tool listing."""
        try:
            if self._client is None:
                await group.start(self._own)
            tools = await self._list_tools()
        except _ERRORS as exc:
            self.connected = False
            self.last_error = f"{type(exc).__name__}: {exc}"
            raise UpstreamError(f"{self.config.name}: {self.last_error}") from exc
        self.connected, self.last_error = True, None
        return tools

    async def _own(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        """Hold the client open on this task until `stop` is called."""
        started = False
        try:
            async with AsyncExitStack() as stack:
                headers = {}
                if self.config.bearer_token:
                    headers["Authorization"] = f"Bearer {self.config.bearer_token}"
                http = httpx2.AsyncClient(
                    transport=_SafeTransport(self._factory(self.config)),
                    headers=headers,
                    timeout=httpx2.Timeout(self.config.timeout_seconds, connect=5.0),
                )
                await stack.enter_async_context(http)
                client = Client(
                    streamable_http_client(self.config.url, http_client=http),
                    mode=self.config.mode,
                    cache=None,
                    read_timeout_seconds=self.config.timeout_seconds,
                    client_info=types.Implementation(name="rippleback-gateway", version="0.1.0"),
                )
                await stack.enter_async_context(client)
                if client.protocol_version in MODERN_PROTOCOL_VERSIONS:
                    self._modern = ModernCaller(http, self.config.url, client.protocol_version)
                self._client, self._stop = client, anyio.Event()
                started = True
                task_status.started()
                await self._stop.wait()
        except _ERRORS:
            if not started:
                raise
            logger.warning("tool server client closed with an error", exc_info=True)
        finally:
            self._client, self._modern, self._stop, self.connected = None, None, None, False

    async def _list_tools(self) -> list[types.Tool]:
        assert self._client is not None
        tools: list[types.Tool] = []
        cursor: str | None = None
        for _ in range(_LIST_PAGE_CAP):
            page = await self._client.list_tools(cursor=cursor)
            tools.extend(page.tools)
            cursor = page.next_cursor
            if cursor is None:
                maps = {t.name: x_mcp_header_map(t.input_schema) for t in tools}
                self._header_maps = {name: m for name, m in maps.items() if m}
                return tools
        raise RuntimeError("tools/list pagination did not terminate")

    async def call(
        self, name: str, arguments: Mapping[str, Any], caller: Mapping[str, Any] | None
    ) -> types.CallToolResult:
        client = self._client
        if client is None or not self.connected:
            raise UpstreamError(f"tool server {self.config.name} is not connected")
        if self._modern is not None:
            return await self._call_modern(self._modern, name, arguments, caller)
        meta = cast(RequestParamsMeta, {"rippleback": dict(caller)}) if caller else None
        try:
            return await client.call_tool(name, dict(arguments), meta=meta)
        except MCPError as exc:
            code = ErrorCode.INVALID if exc.code in (INVALID_PARAMS, METHOD_NOT_FOUND) else None
            message = f"{self.config.name}: {exc.message}"
            raise UpstreamError(message, code or ErrorCode.UPSTREAM_UNAVAILABLE) from exc
        except (ValidationError, RuntimeError) as exc:
            raise UpstreamError(f"{self.config.name} returned an unusable result: {exc}") from exc

    async def _call_modern(
        self,
        caller_: ModernCaller,
        name: str,
        arguments: Mapping[str, Any],
        caller: Mapping[str, Any] | None,
    ) -> types.CallToolResult:
        server = self.config.name
        for attempt in range(2):
            try:
                message = await caller_.call(name, arguments, caller, self._header_maps.get(name))
            except NoResponse as exc:
                raise UpstreamError(f"{server}: {exc}") from exc
            error = message.get("error")
            if error is None:
                break
            if attempt == 0 and isinstance(error, dict) and error.get("code") == HEADER_MISMATCH:
                # The spec's recovery: the tool's schema changed; re-list and resend once.
                try:
                    await self._list_tools()
                except _ERRORS as exc:
                    raise _rpc_error(server, error) from exc
                continue
            raise _rpc_error(server, error)
        result = message.get("result")
        if not isinstance(result, dict) or result.get("resultType", "complete") != "complete":
            raise UpstreamError(f"{server} returned a result the gateway cannot relay")
        try:
            return types.CallToolResult.model_validate(result, by_name=False)
        except ValidationError as exc:
            raise UpstreamError(f"{server} returned an unusable result: {exc}") from exc

    def stop(self) -> None:
        """Ask the owner task to close the client. Calls fail from now on."""
        self.connected = False
        if self._stop is not None:
            self._stop.set()

    def status(self) -> dict[str, Any]:
        return {
            "name": self.config.name,
            "url": self.config.url,
            "trusted": self.config.trusted,
            "mode": self.config.mode,
            "connected": self.connected,
            "last_error": self.last_error,
        }


class UpstreamPool:
    """Every configured tool server, keyed by name. Use inside `running()`."""

    def __init__(
        self, configs: Sequence[UpstreamConfig], transport_factory: TransportFactory | None = None
    ) -> None:
        self._factory = transport_factory
        self._group: TaskGroup | None = None
        self._upstreams: dict[str, Upstream] = {
            config.name: Upstream(config, transport_factory) for config in configs
        }

    @asynccontextmanager
    async def running(self) -> AsyncIterator[UpstreamPool]:
        async with anyio.create_task_group() as group:
            self._group = group
            try:
                yield self
            finally:
                self._group = None
                for upstream in self._upstreams.values():
                    upstream.stop()

    async def start(self, registry: ToolRegistry) -> None:
        """Connect to every server and register its tools; a server that is down is skipped."""
        for name in list(self._upstreams):
            try:
                await self.refresh(name, registry)
            except UpstreamError as exc:
                logger.warning("tool server unavailable", extra={"error": str(exc)})

    async def refresh(self, name: str, registry: ToolRegistry) -> list[str]:
        if self._group is None:
            raise RuntimeError("the upstream pool is not running")
        upstream = self._upstreams[name]
        tools = await upstream.start(self._group)
        return registry.add_upstream_tools(name, trusted=upstream.config.trusted, tools=tools)

    async def add(self, config: UpstreamConfig, registry: ToolRegistry) -> list[str]:
        """Register a new tool server at run time (control API)."""
        if config.name in self._upstreams:
            raise ValueError(f"tool server {config.name} is already registered")
        self._upstreams[config.name] = Upstream(config, self._factory)
        return await self.refresh(config.name, registry)

    def add_local(self, name: str, upstream: Any) -> None:  # noqa: ANN401
        """Register an in-process tool server (the sandbox of
        egister_tool)."""
        self._upstreams[name] = upstream

    def get(self, name: str) -> Upstream:
        return self._upstreams[name]

    def names(self) -> list[str]:
        return sorted(self._upstreams)

    def status(self) -> list[dict[str, Any]]:
        return [self._upstreams[name].status() for name in self.names()]
