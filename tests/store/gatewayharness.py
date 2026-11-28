"""Serve the store tools over MCP Streamable HTTP, next to the W05 fake's effect tools.

`StoreBackedServer` is one MCP endpoint whose store, queue, document and memory tools are the
store server under test (`rippleback.store.StoreServer`) and whose message, spawn and effect tools
are the W05 fake gateway's. The agents see one URL and one bearer token, as in W05.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from agents._fakes import FakeGateway
from agents._fakes.gateway import FakeGatewayServer, _BearerMiddleware
from agents.runtime.client import GatewayConnection, GatewaySession, _decode_result
from harness.generators.g1 import G1Workload
from rippleback.store import Store, StoreServer

STORE_TOOL_PREFIXES = ("store.", "queue.", "doc.", "memory.")


class _EffectToolsOnly:
    """Forwards only the non-store tools of the fake to a server that already has the store's."""

    def __init__(self, server: Any) -> None:
        self._server = server

    def add_tool(self, fn: Callable[..., Awaitable[str]], name: str, **kwargs: Any) -> None:
        if not name.startswith(STORE_TOOL_PREFIXES):
            self._server.add_tool(fn, name=name, **kwargs)


class StoreBackedServer(FakeGatewayServer):
    def __init__(self, store: Store, gateway: FakeGateway, token: str = "w02c-test-token") -> None:
        super().__init__(gateway, token)
        self.store = store
        self._store_server = StoreServer(store)

    @property
    def app(self) -> Callable[..., Awaitable[None]]:
        if self._app is None:
            mcp = self._store_server.mcp
            self._register_tools(_EffectToolsOnly(mcp))  # type: ignore[arg-type]
            base = mcp.streamable_http_app(
                streamable_http_path="/mcp",
                json_response=True,
                stateless_http=True,
                host="127.0.0.1",
            )
            self._app = _BearerMiddleware(base, self.token)
        return self._app


class StoreOnlyServer(FakeGatewayServer):
    """The store server alone, behind the same bearer middleware, for the conformance script."""

    def __init__(self, store: Store, token: str = "w02c-test-token") -> None:
        super().__init__(FakeGateway(), token)
        self.store = store
        self._store_server = StoreServer(store)

    @property
    def app(self) -> Callable[..., Awaitable[None]]:
        if self._app is None:
            base = self._store_server.mcp.streamable_http_app(
                streamable_http_path="/mcp",
                json_response=True,
                stateless_http=True,
                host="127.0.0.1",
            )
            self._app = _BearerMiddleware(base, self.token)
        return self._app


@asynccontextmanager
async def serving(server: FakeGatewayServer) -> AsyncIterator[GatewayConnection]:
    async with server.running() as url:
        yield GatewayConnection(url=url, bearer_token=server.token)


async def raw_call(session: GatewaySession, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Call a tool and return its payload as sent, errors included."""
    inner = session._session
    assert inner is not None
    return _decode_result(await inner.call_tool(name, arguments))


def seed_store(store: Store, workload: G1Workload) -> None:
    """Load a G1 workload into a store through its public methods, as FakeGateway.seed_workload."""
    for record in workload.records:
        store.create_with_key(record.table, record.key, copy.deepcopy(record.value))
    for document in workload.documents:
        store.put_document(
            document.doc_id,
            {
                "doc_id": document.doc_id,
                "invoice_key": document.invoice_key,
                "html": document.html,
                "text": document.text,
            },
        )
    for queue_name, items in workload.queues.items():
        store.seed_queue(
            queue_name,
            [{"item_id": item.item_id, "invoice_key": item.invoice_key} for item in items],
        )


def store_snapshot(store: Store) -> dict[str, dict[str, dict[str, Any]]]:
    """Live records by table and key, rebuilt by replaying the store's version history."""
    from rippleback.store import replay_versions

    state: dict[str, dict[str, dict[str, Any]]] = {}
    for key, value in replay_versions(store.versions()).items():
        state.setdefault(key.split(":", 1)[0], {})[key] = value
    return state


def run(coroutine: Awaitable[Any]) -> Any:
    return asyncio.run(coroutine)  # type: ignore[arg-type]
