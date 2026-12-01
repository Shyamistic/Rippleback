"""A small fake of the W02 store tool server, returning `_meta.rippleback` like the real one will.

It serves `store.get`, `store.write`, `store.query`, `queue.claim` and `msg.send` over MCP
Streamable HTTP (2026-07-28 and legacy revisions, stateless, JSON responses). Every result carries
the contract's summary lists and the W03 `events` extension (see capture.py). Records live in
memory. W02 replaces this module; nothing outside tests and the development compose stack uses it.

    python -m rippleback.gateway._fake_store --host 127.0.0.1 --port 8090
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import mcp_types as types
from mcp.server import Server, ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from .canonical import json_hash
from .errors import ErrorCode, error_payload

IMMUTABLE = {"invoice": {"invoice_number", "vendor_id"}, "vendor": {"vendor_id"}}
FIELDS = {
    "invoice": ["invoice_number", "vendor_id", "amount_minor", "currency", "status"],
    "vendor": ["vendor_id", "name", "status"],
}
SEED: dict[str, dict[str, Any]] = {
    "invoice:INV-1": {
        "invoice_number": "INV-1",
        "vendor_id": "V1",
        "amount_minor": 125000,
        "currency": "EUR",
        "status": "received",
    },
    "invoice:INV-2": {
        "invoice_number": "INV-2",
        "vendor_id": "V1",
        "amount_minor": 99000,
        "currency": "EUR",
        "status": "approved",
    },
    "vendor:V1": {"vendor_id": "V1", "name": "Acme GmbH", "status": "active"},
}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}


STRING = {"type": "string"}
TOOLS = [
    types.Tool(name="store.get", input_schema=_schema({"key": STRING}, ["key"])),
    types.Tool(
        name="store.write",
        input_schema=_schema(
            {"key": STRING, "base_version": STRING, "value": {"type": "object"}},
            ["key", "base_version", "value"],
        ),
    ),
    types.Tool(
        name="store.query",
        input_schema=_schema({"table": STRING, "predicate": {"type": "object"}}, ["table"]),
    ),
    types.Tool(name="queue.claim", input_schema=_schema({"queue": STRING}, ["queue"])),
    types.Tool(
        name="msg.send", input_schema=_schema({"to": STRING, "body": STRING}, ["to", "body"])
    ),
]


@dataclass
class FakeStore:
    versions: dict[str, list[tuple[str, dict[str, Any]]]] = field(default_factory=dict)
    queues: dict[str, list[str]] = field(default_factory=dict)
    claims: dict[str, str] = field(default_factory=dict)
    _counter: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    @classmethod
    def seeded(cls) -> FakeStore:
        store = cls()
        for key, value in SEED.items():
            store.versions[key] = [(store._mint("v"), dict(value))]
        return store

    def _mint(self, prefix: str) -> str:
        return f"{prefix}-{next(self._counter)}"

    def live(self, key: str) -> tuple[str, dict[str, Any]] | None:
        history = self.versions.get(key)
        return history[-1] if history else None


def _ok(payload: dict[str, Any], block: dict[str, Any]) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, sort_keys=True))],
        structured_content=payload,
        _meta={"rippleback": block},
    )


def _err(
    code: ErrorCode, message: str, block: dict[str, Any] | None = None
) -> types.CallToolResult:
    """An error result. `block` names what decided the error (contracts/tools.md section 3)."""
    payload = error_payload(code, message)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, sort_keys=True))],
        structured_content=payload,
        is_error=True,
        _meta={"rippleback": block or {"reads": [], "writes": []}},
    )


def _missing(key: str) -> types.CallToolResult:
    """RB_NOT_FOUND for a key that never existed: a read listing the key, nothing derived."""
    block = {"reads": [], "events": [_read("key_lookup", [], record_keys=[key])]}
    return _err(ErrorCode.NOT_FOUND, f"no record {key}", block)


def _read(primitive: str, versions: list[str], **extra: object) -> dict[str, Any]:
    return {"kind": "read", "payload": {"primitive": primitive, "versions": versions, **extra}}


class FakeStoreTools:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def call(
        self, name: str, args: Mapping[str, Any], caller: Mapping[str, Any]
    ) -> types.CallToolResult:
        handler = {
            "store.get": self.get,
            "store.write": self.write,
            "store.query": self.query,
            "queue.claim": self.claim,
            "msg.send": self.send,
        }.get(name)
        if handler is None:
            return _err(ErrorCode.NOT_FOUND, f"no tool {name}")
        return handler(args, caller)

    def get(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        live = self.store.live(str(args.get("key")))
        if live is None:
            return _missing(str(args.get("key")))
        ref = f"version:{live[0]}"
        record = {"key": args["key"], "version": ref, "value": live[1]}
        return _ok({"record": record}, {"reads": [ref], "events": [_read("key_lookup", [ref])]})

    def write(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        key, value = str(args.get("key")), args.get("value")
        live = self.store.live(key)
        if live is None:
            return _missing(key)
        base = f"version:{live[0]}"
        if args.get("base_version") != base:
            # The live version decided the conflict, so the error result derives from it.
            message = f"base_version is not the live version of {key}"
            return _err(ErrorCode.CONFLICT, message, {"reads": [base], "writes": []})
        if not isinstance(value, dict):
            return _err(ErrorCode.INVALID, "value must be an object")
        version = self.store._mint("v")
        self.store.versions[key].append((version, dict(value)))
        ref = f"version:{version}"
        changed = sorted(k for k in value if live[1].get(k) != value[k])
        write = {
            "version": ref,
            "record_key": key,
            "table": key.split(":", 1)[0],
            "op": "update",
            "base_version": base,
            "value_hash": json_hash(value),
            "fields_written": changed,
        }
        block = {
            "reads": [base],
            "writes": [ref],
            "events": [_read("key_lookup", [base]), {"kind": "write", "payload": write}],
        }
        return _ok({"version": ref}, block)

    def query(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        table = str(args.get("table"))
        if table not in FIELDS:
            return _err(ErrorCode.INVALID, f"unknown table {table}")
        clauses = (args.get("predicate") or {}).get("clauses", [])
        rows: list[dict[str, Any]] = []
        for key, history in sorted(self.store.versions.items()):
            version, value = history[-1]
            if key.startswith(f"{table}:") and all(
                value.get(c["field"]) == c["value"] for c in clauses
            ):
                rows.append({"key": key, "version": f"version:{version}", "value": value})
        fields = sorted({c["field"] for c in clauses})
        predicate_id = self.store._mint("pr")
        payload = {
            "predicate_id": predicate_id,
            "table": table,
            "predicate": {"expr": json.dumps(clauses, sort_keys=True), "fields": fields},
            "mutable_fields": [f for f in FIELDS[table] if f not in IMMUTABLE[table]],
            "result_versions": [row["version"] for row in rows],
        }
        block = {
            "reads": payload["result_versions"],
            "predicate_id": predicate_id,
            "events": [{"kind": "predicate_read", "payload": payload}],
        }
        return _ok({"records": rows}, block)

    def claim(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        queue = str(args.get("queue"))
        items = self.store.queues.get(queue, [])
        if not items:
            return _err(ErrorCode.NOT_FOUND, f"queue {queue} is empty")
        head = f"message:{items[0]}"
        if head in (caller.get("fenced") or ()):
            # An open fence holds the head (D00-60): nothing is claimed, the item stays queued.
            message = f"{head} is held by an open incident; retry after the repair"
            return _err(ErrorCode.FENCED, message, {"reads": [head], "writes": []})
        item = items.pop(0)
        self.store.claims[item] = str(caller.get("task_id", ""))
        ref = f"message:{item}"
        return _ok({"item": ref}, {"reads": [], "claimed": ref})

    def send(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        to, body = str(args.get("to")), str(args.get("body"))
        message = self.store._mint("m")
        self.store.queues.setdefault(f"inbox.{to}", []).append(message)
        send = {
            "message": f"message:{message}",
            "to_agent": to,
            "payload_hash": json_hash({"to": to, "body": body}),
            "protocol": "mcp_msg",
        }
        block = {"reads": [], "writes": [], "events": [{"kind": "msg_send", "payload": send}]}
        return _ok({"message_id": f"message:{message}"}, block)


class FakeStoreServer:
    """The fake store as an MCP server and a Starlette app."""

    def __init__(self, store: FakeStore | None = None) -> None:
        self.store = store or FakeStore.seeded()
        self.tools = FakeStoreTools(self.store)
        self.calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        schemas = {tool.name: tool.input_schema for tool in TOOLS}
        # Without get_tool_input_schema the SDK runs the whole tools/list handler on every
        # tools/call that has arguments, to check Mcp-Param headers. W02 should set it too.
        self.server: Server[Any] = Server(
            "rippleback-fake-store",
            version="0.1.0",
            on_list_tools=self._list_tools,
            on_call_tool=self._call_tool,
            get_tool_input_schema=schemas.get,
        )
        self.server.middleware = []
        self.app: Starlette = self.server.streamable_http_app(
            streamable_http_path="/mcp",
            json_response=True,
            stateless_http=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

    async def _list_tools(
        self, ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def _call_tool(
        self, ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        raw = (params.meta or {}).get("rippleback")
        caller: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
        arguments = dict(params.arguments or {})
        self.calls.append((params.name, arguments, caller))
        return self.tools.call(params.name, arguments, caller)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[FakeStoreServer]:
        """Run the session manager without an ASGI lifespan (in-process tests)."""
        async with self.server.session_manager.run():
            yield self


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()
    loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    uvicorn.run(
        FakeStoreServer().app,
        host=args.host,
        port=args.port,
        loop=loop,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
