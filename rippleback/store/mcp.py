"""MCP Streamable HTTP adapter for the store."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from mcp.server.mcpserver import MCPServer

from .server import Store, StoreError


class StoreServer:
    """Expose a :class:`Store` through the official MCP server."""

    def __init__(self, store: Store | None = None) -> None:
        self.store = store or Store()
        self.mcp = MCPServer(name="rippleback-store", version="0.1.0")
        self._register()

    @property
    def app(self) -> Callable[..., Awaitable[None]]:
        return self.mcp.streamable_http_app(
            streamable_http_path="/mcp", json_response=True, stateless_http=True, host="127.0.0.1"
        )

    def _register(self) -> None:
        async def call(name: str, arguments: Mapping[str, Any]) -> str:
            try:
                method = cast(
                    Callable[..., dict[str, Any]],
                    {
                        "store.get": self.store.get,
                        "store.get_many": self.store.get_many,
                        "store.query": self.store.query,
                        "store.write": self.store.write,
                        "store.create": self.store.create,
                        "store.delete": self.store.delete,
                        "queue.claim": self.store.queue_claim,
                        "queue.complete": self.store.queue_complete,
                        "doc.get": self.store.doc_get,
                        "memory.get": self.store.memory_get,
                        "memory.put": self.store.memory_put,
                    }[name],
                )
                result = method(**dict(arguments))
                return json.dumps(result, separators=(",", ":"))
            except StoreError as error:
                return json.dumps(
                    {
                        "error": error.code,
                        "message": error.message,
                        "derived_from": error.derived_from,
                    },
                    separators=(",", ":"),
                )
            except (KeyError, TypeError, ValueError) as error:
                return json.dumps(
                    {"error": "RB_INVALID", "message": str(error), "derived_from": []},
                    separators=(",", ":"),
                )

        async def get(key: str) -> str:
            return await call("store.get", {"key": key})

        async def get_many(keys: list[str]) -> str:
            return await call("store.get_many", {"keys": keys})

        async def query(table: str, predicate: dict[str, object]) -> str:
            return await call("store.query", {"table": table, "predicate": predicate})

        async def write(key: str, base_version: str, value: dict[str, object]) -> str:
            return await call(
                "store.write", {"key": key, "base_version": base_version, "value": value}
            )

        async def create(table: str, value: dict[str, object]) -> str:
            return await call("store.create", {"table": table, "value": value})

        async def delete(key: str, base_version: str) -> str:
            return await call("store.delete", {"key": key, "base_version": base_version})

        async def claim(queue: str) -> str:
            return await call("queue.claim", {"queue": queue})

        async def complete(item: str, outcome: str) -> str:
            return await call("queue.complete", {"item": item, "outcome": outcome})

        async def doc(doc_id: str) -> str:
            return await call("doc.get", {"doc_id": doc_id})

        async def memory_get(key: str) -> str:
            return await call("memory.get", {"key": key})

        async def memory_put(key: str, value: dict[str, object]) -> str:
            return await call("memory.put", {"key": key, "value": value})

        tools: dict[str, Callable[..., Awaitable[str]]] = {
            "store.get": get,
            "store.get_many": get_many,
            "store.query": query,
            "store.write": write,
            "store.create": create,
            "store.delete": delete,
            "queue.claim": claim,
            "queue.complete": complete,
            "doc.get": doc,
            "memory.get": memory_get,
            "memory.put": memory_put,
        }
        for name, function in tools.items():
            self.mcp.add_tool(function, name=name, structured_output=False)


__all__ = ["StoreServer"]
