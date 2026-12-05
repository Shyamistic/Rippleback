"""MCP Streamable HTTP adapter for the store, in the shape the gateway expects.

Behind the gateway (contracts/tools.md section 2, W03 capture.py):

* the Rippleback block travels in ``CallToolResult._meta.rippleback``, never in the tool's JSON
  text, and carries an ``events`` list with the call's own events, in order;
* an error is an ``isError: true`` result whose block lists the versions that decided it in
  ``reads`` (D00-43), so the gateway can fill ``derived_from``;
* the store appends nothing to a ledger of its own while serving MCP. The gateway is the single
  writer of events (A4), so the events are collected per call and returned, not committed.

A store used in process with its own ledger (unit tests) keeps working: only this adapter
collects.

Repair tools (`store.restore` and the as-of reads, D00-59) are served over MCP only to a caller
whose role or epoch, forwarded by the gateway in `_meta.rippleback`, makes it a repair task. The
gateway refuses them earlier; this check makes a call that skipped the gateway fail closed.
`StoreServer.call` is the in-process entry (tests, the simulation) and does not check.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any, cast

import anyio.to_thread
import mcp_types as types
from mcp.server import Server, ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from rippleback.gateway.repair_role import REPAIR_TOOLS, denial_reason, is_repair_caller

from .server import Store, StoreError
from .workspace import Workspace

_STRING = {"type": "string"}
_OBJECT = {"type": "object"}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}


TOOLS = [
    types.Tool(name="store.get", input_schema=_schema({"key": _STRING}, ["key"])),
    types.Tool(
        name="store.get_many",
        input_schema=_schema({"keys": {"type": "array", "items": _STRING}}, ["keys"]),
    ),
    types.Tool(
        name="store.query",
        input_schema=_schema({"table": _STRING, "predicate": _OBJECT}, ["table"]),
    ),
    types.Tool(
        name="store.write",
        input_schema=_schema(
            {"key": _STRING, "base_version": _STRING, "value": _OBJECT},
            ["key", "base_version", "value"],
        ),
    ),
    types.Tool(
        name="store.create",
        input_schema=_schema({"table": _STRING, "value": _OBJECT}, ["table", "value"]),
    ),
    types.Tool(
        name="store.delete",
        input_schema=_schema({"key": _STRING, "base_version": _STRING}, ["key", "base_version"]),
    ),
    types.Tool(name="queue.claim", input_schema=_schema({"queue": _STRING}, ["queue"])),
    types.Tool(
        name="queue.complete",
        input_schema=_schema({"item": _STRING, "outcome": _STRING}, ["item", "outcome"]),
    ),
    types.Tool(
        name="store.restore",
        input_schema=_schema(
            {"key": _STRING, "base_version": _STRING, "source_version": _STRING},
            ["key", "base_version"],
        ),
    ),
    types.Tool(
        name="store.get_many_as_of",
        input_schema=_schema({"versions": _OBJECT}, ["versions"]),
    ),
    types.Tool(
        name="store.query_as_of",
        input_schema=_schema(
            {"table": _STRING, "predicate": _OBJECT, "versions": _OBJECT},
            ["table", "versions"],
        ),
    ),
    types.Tool(name="doc.get", input_schema=_schema({"doc_id": _STRING}, ["doc_id"])),
    types.Tool(name="memory.get", input_schema=_schema({"key": _STRING}, ["key"])),
    types.Tool(
        name="memory.put",
        input_schema=_schema({"key": _STRING, "value": _OBJECT}, ["key", "value"]),
    ),
    types.Tool(
        name="ws.create",
        description="Create a workspace document or note. kind is document (default) or note.",
        input_schema=_schema(
            {"title": _STRING, "body": _STRING, "kind": _STRING, "doc_id": _STRING},
            ["title", "body"],
        ),
    ),
    types.Tool(
        name="ws.read",
        description="Read a workspace document or note by its id.",
        input_schema=_schema({"doc_id": _STRING}, ["doc_id"]),
    ),
    types.Tool(
        name="ws.update",
        description="Replace (body), extend (append) or retitle a workspace document or note.",
        input_schema=_schema(
            {"doc_id": _STRING, "body": _STRING, "append": _STRING, "title": _STRING}, ["doc_id"]
        ),
    ),
    types.Tool(
        name="ws.delete",
        description="Delete one workspace document or note (a new version, so it can be restored).",
        input_schema=_schema({"doc_id": _STRING}, ["doc_id"]),
    ),
    types.Tool(
        name="ws.list",
        description="List workspace documents and notes, optionally of one kind.",
        input_schema=_schema({"kind": _STRING}, []),
    ),
    types.Tool(
        name="rec.put",
        description="Create or update a structured record: collection, id, and its fields.",
        input_schema=_schema(
            {"collection": _STRING, "id": _STRING, "fields": _OBJECT},
            ["collection", "id", "fields"],
        ),
    ),
    types.Tool(
        name="rec.get",
        description="Read one structured record by collection and id.",
        input_schema=_schema({"collection": _STRING, "id": _STRING}, ["collection", "id"]),
    ),
    types.Tool(
        name="rec.list",
        description="List the records of a collection, optionally where fields equal given values.",
        input_schema=_schema({"collection": _STRING, "where": _OBJECT}, ["collection"]),
    ),
    types.Tool(
        name="rec.delete",
        description="Delete one structured record (a new version, so it can be restored).",
        input_schema=_schema({"collection": _STRING, "id": _STRING}, ["collection", "id"]),
    ),
    types.Tool(
        name="calc.eval",
        description="Evaluate an arithmetic expression, for example '2450 * 0.18'.",
        input_schema=_schema({"expression": _STRING}, ["expression"]),
    ),
    types.Tool(
        name="calc.stats",
        description="Count, sum, mean, median, min, max and standard deviation of numbers.",
        input_schema=_schema(
            {"values": {"type": "array", "items": {"type": "number"}}}, ["values"]
        ),
    ),
]


class StoreServer:
    """Expose a :class:`Store` as an MCP server.

    ``allowed_hosts`` turns the SDK's DNS-rebinding check on for exactly those ``Host`` values
    (for example ``["store:8090"]``). With none, the check is off, because the server sits on an
    internal network behind the gateway and a service name would otherwise be refused with 421.
    """

    def __init__(
        self,
        store: Store | None = None,
        *,
        allowed_hosts: Sequence[str] | None = None,
    ) -> None:
        self.store = store or Store()
        self.store.prepare_for_gateway()
        self.methods: dict[str, Callable[..., dict[str, Any]]] = {
            "store.get": self.store.get,
            "store.get_many": self.store.get_many,
            "store.query": self.store.query,
            "store.write": self.store.write,
            "store.create": self.store.create,
            "store.delete": self.store.delete,
            "store.restore": self.store.restore,
            "store.get_many_as_of": self.store.get_many_as_of,
            "store.query_as_of": self.store.query_as_of,
            "queue.claim": self.store.queue_claim,
            "queue.complete": self.store.queue_complete,
            "doc.get": self.store.doc_get,
            "memory.get": self.store.memory_get,
            "memory.put": self.store.memory_put,
        }
        self.methods.update(Workspace(self.store).methods)
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=bool(allowed_hosts),
            allowed_hosts=list(allowed_hosts or []),
        )
        # With get_tool_input_schema the SDK does not rerun tools/list on every call.
        self.server: Server[Any] = Server(
            "rippleback-store",
            version="0.1.0",
            on_list_tools=self._list_tools,
            on_call_tool=self._call_tool,
            get_tool_input_schema={tool.name: tool.input_schema for tool in TOOLS}.get,
        )
        self.server.middleware = []
        self.app: Starlette = self.server.streamable_http_app(
            streamable_http_path="/mcp",
            json_response=True,
            stateless_http=True,
            transport_security=security,
        )

    async def _list_tools(
        self, ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def _call_tool(
        self, ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        arguments = dict(params.arguments or {})
        if params.name in REPAIR_TOOLS:
            role, epoch = _forwarded_caller(ctx.meta)
            if not is_repair_caller(role, epoch):
                return _error("RB_DENIED", denial_reason(params.name, role), [], [])
        fenced = _forwarded_fenced(ctx.meta)
        return await anyio.to_thread.run_sync(
            lambda: self.call(params.name, arguments, fenced=fenced)
        )

    def call(
        self, name: str, arguments: Mapping[str, Any], *, fenced: Collection[str] = ()
    ) -> types.CallToolResult:
        """Run one tool and return the MCP result with the block in ``_meta``.

        `fenced` is the set of items an open fence holds, which the gateway forwards with a
        `queue.claim` (D00-60). It is never read from the agent's own arguments.
        """
        with self.store.collect() as events:
            try:
                method = self.methods.get(name)
                if method is None:
                    raise StoreError("RB_INVALID", f"no tool {name}")
                args = dict(arguments)
                if name == "queue.claim":
                    args["fenced"] = tuple(fenced)
                result = method(**args)
            except StoreError as error:
                return _error(error.code, error.message, error.derived_from, events)
            except (KeyError, TypeError, ValueError) as error:
                return _error("RB_INVALID", str(error), [], events)
        payload = {key: value for key, value in result.items() if key != "_meta"}
        block = dict(cast(Mapping[str, Any], result.get("_meta", {}).get("rippleback", {})))
        block["events"] = events
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(payload, sort_keys=True))],
            structured_content=payload,
            _meta={"rippleback": block},
        )

    @asynccontextmanager
    async def running(self) -> AsyncIterator[StoreServer]:
        """Run the session manager without an ASGI lifespan (in-process tests)."""
        async with self.server.session_manager.run():
            yield self


def _forwarded_caller(meta: Mapping[str, Any] | None) -> tuple[str | None, object]:
    """The caller's role and epoch as the gateway forwarded them in `_meta.rippleback`."""
    block = (meta or {}).get("rippleback")
    if not isinstance(block, Mapping):
        return None, None
    role = block.get("role")
    return (role if isinstance(role, str) else None), block.get("epoch")


def _forwarded_fenced(meta: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The held items the gateway forwarded in `_meta.rippleback.fenced` (D00-60)."""
    block = (meta or {}).get("rippleback")
    held = block.get("fenced") if isinstance(block, Mapping) else None
    if not isinstance(held, list):
        return ()
    return tuple(ref for ref in held if isinstance(ref, str))


def _error(
    code: str, message: str, derived_from: list[str], events: list[dict[str, Any]]
) -> types.CallToolResult:
    payload = {"error": code, "message": message}
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, sort_keys=True))],
        structured_content=payload,
        is_error=True,
        _meta={"rippleback": {"reads": derived_from, "writes": [], "events": events}},
    )


__all__ = ["TOOLS", "StoreServer"]
