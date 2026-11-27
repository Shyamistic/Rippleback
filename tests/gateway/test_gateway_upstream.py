"""The upstream MCP client: listing, calling, caller metadata, and surviving a dead tool server."""

from __future__ import annotations

from typing import Any

import anyio
import httpx2
import pytest

from rippleback.gateway._fake_store import FakeStoreServer
from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.upstream import UpstreamConfig, UpstreamError, UpstreamPool

STORE = UpstreamConfig(name="store", url="http://store/mcp", trusted=True)


class Switchable(httpx2.AsyncBaseTransport):
    """An ASGI transport that can be made unreachable."""

    def __init__(self, app: Any) -> None:
        self.inner = httpx2.ASGITransport(app=app)
        self.down = False

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            raise httpx2.ConnectError("connection refused", request=request)
        return await self.inner.handle_async_request(request)


@pytest.mark.parametrize("mode", ["2026-07-28", "auto", "legacy"])
def test_pool_lists_registers_and_calls_with_caller_metadata(mode: str) -> None:
    fake = FakeStoreServer()
    config = UpstreamConfig(name="store", url="http://store/mcp", trusted=True, mode=mode)

    async def run() -> None:
        async with fake.running():
            pool = UpstreamPool([config], lambda _: httpx2.ASGITransport(app=fake.app))
            registry = ToolRegistry()
            async with pool.running():
                await pool.start(registry)
                assert pool.status()[0]["connected"]
                assert [t.name for t in registry.listing()] == [
                    "msg.send",
                    "queue.claim",
                    "store.get",
                    "store.query",
                    "store.write",
                ]
                caller = {"agent_id": "matcher-1", "task_id": "task-1", "call_id": "call-1"}
                result = await pool.get("store").call("store.get", {"key": "invoice:INV-1"}, caller)
                assert not result.is_error
                assert result.meta is not None and result.meta["rippleback"]["reads"]
                assert fake.calls[-1] == ("store.get", {"key": "invoice:INV-1"}, caller)

    anyio.run(run)


@pytest.mark.parametrize("mode", ["2026-07-28", "auto"])
def test_unreachable_server_is_skipped_at_start_and_fails_calls_without_crashing(mode: str) -> None:
    fake = FakeStoreServer()
    transport = Switchable(fake.app)
    config = UpstreamConfig(name="store", url="http://store/mcp", trusted=True, mode=mode)

    async def run() -> None:
        async with fake.running():
            pool = UpstreamPool([config], lambda _: transport)
            registry = ToolRegistry()
            async with pool.running():
                transport.down = True
                await pool.start(registry)
                status = pool.status()[0]
                assert not status["connected"]
                assert status["last_error"]
                assert registry.listing() == []
                with pytest.raises(UpstreamError):
                    await pool.get("store").call("store.get", {"key": "invoice:INV-1"}, None)

                transport.down = False
                assert "store.get" in await pool.refresh("store", registry)
                transport.down = True
                with pytest.raises(UpstreamError) as info:
                    await pool.get("store").call("store.get", {"key": "invoice:INV-1"}, None)
                assert info.value.code is ErrorCode.UPSTREAM_UNAVAILABLE
                transport.down = False
                again = await pool.get("store").call("store.get", {"key": "invoice:INV-1"}, None)
                assert not again.is_error

    anyio.run(run)


def test_add_registers_a_new_server_once_and_refresh_needs_a_running_pool() -> None:
    fake = FakeStoreServer()

    async def run() -> None:
        async with fake.running():
            pool = UpstreamPool([], lambda _: httpx2.ASGITransport(app=fake.app))
            registry = ToolRegistry()
            third = UpstreamConfig(name="third", url="http://store/mcp", trusted=False)
            with pytest.raises(RuntimeError):
                await pool.add(third, registry)
            pool = UpstreamPool([], lambda _: httpx2.ASGITransport(app=fake.app))
            async with pool.running():
                assert "store.get" in await pool.add(third, registry)
                entry = registry.get("store.get")
                assert entry is not None and not entry.trusted and not entry.classified
                with pytest.raises(ValueError):
                    await pool.add(
                        UpstreamConfig(name="third", url="http://x/mcp", trusted=False), registry
                    )

    anyio.run(run)
