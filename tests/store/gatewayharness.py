"""Run W05's fake gateway and the store server on the same tool calls.

`StoreBackedGateway` is the W05 fake with its store, queue, document and memory tools delegated to
`rippleback.store.StoreServer.call`, so the four-agent workload runs against the store's tool layer
and the fake keeps only messages, spawns and effects. `serve` puts any ASGI app on a loopback port
behind the fake's bearer middleware, so a script can reach the store server over real MCP HTTP.
"""

from __future__ import annotations

import asyncio
import copy
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from agents._fakes import FakeGateway
from agents._fakes.gateway import _BearerMiddleware
from agents.runtime.client import GatewayConnection, GatewaySession, _decode_result
from harness.generators.g1 import G1Workload
from rippleback.store import Store, StoreServer, replay_versions

STORE_TOOL_PREFIXES = ("store.", "queue.", "doc.", "memory.")


class StoreBackedGateway(FakeGateway):
    def __init__(self, store: Store) -> None:
        super().__init__()
        self.store = store
        self.server = StoreServer(store)
        self.store_events: list[dict[str, Any]] = []

    def _dispatch(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not name.startswith(STORE_TOOL_PREFIXES):
            return super()._dispatch(name, arguments)
        result = self.server.call(name, arguments)
        block = (result.meta or {}).get("rippleback", {})
        self.store_events.extend(block.get("events", []))
        payload = result.structured_content
        assert isinstance(payload, dict)
        return payload


@asynccontextmanager
async def serve(
    app: Callable[..., Awaitable[None]], token: str
) -> AsyncIterator[GatewayConnection]:
    """Run `app` on an ephemeral loopback port behind a bearer check and yield its connection."""
    import uvicorn

    server = uvicorn.Server(
        # h11, not httptools: on Windows with Python 3.13.9 the httptools parser intermittently
        # dies with an access violation in `on_headers_complete`, which hangs the client.
        uvicorn.Config(
            _BearerMiddleware(app, token), host="127.0.0.1", port=0, log_level="error", http="h11"
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(500):
            if server.started and server.servers:
                break
            await asyncio.sleep(0.01)
        if not server.started or not server.servers:
            raise RuntimeError("server did not start")
        port = server.servers[0].sockets[0].getsockname()[1]
        yield GatewayConnection(url=f"http://127.0.0.1:{port}/mcp", bearer_token=token)
    finally:
        server.should_exit = True
        await task


async def raw_call(
    session: GatewaySession, name: str, arguments: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Call a tool; return its payload and its `_meta.rippleback` block, errors included."""
    inner = session._session
    assert inner is not None
    result = await inner.call_tool(name, arguments)
    return _decode_result(result), dict((result.meta or {}).get("rippleback", {}))


def seed_store(store: Store, workload: G1Workload) -> None:
    """Load a G1 workload through the store's public methods, as FakeGateway.seed_workload."""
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
    state: dict[str, dict[str, dict[str, Any]]] = {}
    for key, value in replay_versions(store.versions()).items():
        state.setdefault(key.split(":", 1)[0], {})[key] = value
    return state


_ALIASED = re.compile(r"^(version:[A-Za-z0-9._:-]+|pr_\d+)$")


class Aliases:
    """Rename version and predicate ids by first appearance, so backends can be compared."""

    def __init__(self) -> None:
        self._names: dict[str, str] = {}

    def __call__(self, value: Any) -> Any:
        if isinstance(value, str) and _ALIASED.match(value):
            return self._names.setdefault(value, f"<id{len(self._names) + 1}>")
        if isinstance(value, list):
            return [self(item) for item in value]
        if isinstance(value, dict):
            return {key: self(item) for key, item in value.items()}
        return value
