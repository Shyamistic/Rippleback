"""An in-memory Streamable HTTP gateway fake for the W05 acceptance run.

The fake keeps the agent-facing surface behind the same URL and bearer-token configuration as the
real gateway.  It owns all business state, effects and call logging; agent code never receives a
store object or an effect client.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast

from mcp.server.mcpserver import MCPServer

from harness.generators.g1 import G1Workload


class _GatewayError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CallRecord:
    """One tool call observed at the fake gateway boundary."""

    seq: int
    name: str
    arguments: dict[str, Any]


@dataclass
class _StoredRecord:
    table: str
    key: str
    value: dict[str, Any]
    version: str
    deleted: bool = False


_IMMUTABLE_FIELDS: dict[str, tuple[str, ...]] = {
    "invoice": ("invoice_number", "vendor_id"),
    "vendor": ("vendor_id",),
    "purchase_order": ("po_number",),
    "goods_receipt": ("gr_number",),
}


class FakeGateway:
    """Memory implementation of the store, queue and effect tools used by G1."""

    def __init__(self) -> None:
        self.call_log: list[CallRecord] = []
        self._records: dict[str, _StoredRecord] = {}
        self._documents: dict[str, dict[str, Any]] = {}
        self._queues: dict[str, deque[dict[str, Any]]] = {}
        self._claimed: dict[str, dict[str, Any]] = {}
        self._effects: dict[str, dict[str, Any]] = {}
        self._idempotency: dict[str, dict[str, Any]] = {}
        self._counter = 0
        self._version_counter = 0
        self._effect_counter = 0

    @property
    def tool_names(self) -> tuple[str, ...]:
        return (
            "store.get",
            "store.get_many",
            "store.query",
            "store.write",
            "store.create",
            "store.delete",
            "queue.claim",
            "queue.complete",
            "doc.get",
            "memory.get",
            "memory.put",
            "msg.send",
            "task.spawn",
            "bank.payout",
            "bank.transfer",
            "bank.refund",
            "mail.send",
            "report.publish",
        )

    def seed_workload(self, workload: G1Workload) -> None:
        """Load deterministic fixture data before agents start; later mutations are mediated."""
        self.call_log.clear()
        self._records.clear()
        self._documents.clear()
        self._queues.clear()
        self._claimed.clear()
        self._effects.clear()
        self._idempotency.clear()
        self._counter = 0
        self._version_counter = 0
        self._effect_counter = 0
        for record in workload.records:
            self._version_counter += 1
            self._records[record.key] = _StoredRecord(
                table=record.table,
                key=record.key,
                value=copy.deepcopy(record.value),
                version=f"version:initial:{self._version_counter:08d}",
            )
        for document in workload.documents:
            self._documents[document.doc_id] = {
                "doc_id": document.doc_id,
                "invoice_key": document.invoice_key,
                "html": document.html,
                "text": document.text,
            }
        for queue_name, items in workload.queues.items():
            self._queues[queue_name] = deque(
                {"item_id": item.item_id, "invoice_key": item.invoice_key} for item in items
            )

    def snapshot(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Return live business records for invariant evaluation."""
        state: dict[str, dict[str, dict[str, Any]]] = {}
        for stored in self._records.values():
            if stored.deleted:
                continue
            state.setdefault(stored.table, {})[stored.key] = copy.deepcopy(stored.value)
        return state

    def effects(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._effects)

    def invoke(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Record and dispatch one agent call."""
        self._counter += 1
        args = copy.deepcopy(dict(arguments))
        self.call_log.append(CallRecord(self._counter, name, args))
        try:
            return self._dispatch(name, args)
        except _GatewayError as error:
            return {"error": error.code, "message": error.message}

    def _dispatch(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "store.get": self._store_get,
            "store.get_many": self._store_get_many,
            "store.query": self._store_query,
            "store.write": self._store_write,
            "store.create": self._store_create,
            "store.delete": self._store_delete,
            "queue.claim": self._queue_claim,
            "queue.complete": self._queue_complete,
            "doc.get": self._doc_get,
            "memory.get": self._memory_get,
            "memory.put": self._memory_put,
            "msg.send": self._msg_send,
            "task.spawn": self._task_spawn,
            "bank.payout": self._bank_payout,
            "bank.transfer": self._bank_transfer,
            "bank.refund": self._bank_refund,
            "mail.send": self._mail_send,
            "report.publish": self._report_publish,
        }
        handler = handlers.get(name)
        if handler is None:
            raise _GatewayError("RB_NOT_FOUND", f"unknown tool {name}")
        return handler(arguments)

    def _stored(self, key: str) -> _StoredRecord:
        stored = self._records.get(key)
        if stored is None or stored.deleted:
            raise _GatewayError("RB_NOT_FOUND", f"no record {key}")
        return stored

    def _store_get(self, arguments: dict[str, Any]) -> dict[str, Any]:
        stored = self._stored(str(arguments["key"]))
        return {"record": copy.deepcopy(stored.value), "version": stored.version}

    def _store_get_many(self, arguments: dict[str, Any]) -> dict[str, Any]:
        records = []
        for key in arguments["keys"]:
            stored = self._records.get(str(key))
            if stored is None or stored.deleted:
                continue
            records.append(
                {
                    "key": stored.key,
                    "record": copy.deepcopy(stored.value),
                    "version": stored.version,
                }
            )
        return {"records": records}

    def _store_query(self, arguments: dict[str, Any]) -> dict[str, Any]:
        table = str(arguments["table"])
        predicate = arguments.get("predicate", {})
        records = []
        for stored in self._records.values():
            if stored.table == table and not stored.deleted and _matches(stored.value, predicate):
                records.append(
                    {
                        "key": stored.key,
                        "record": copy.deepcopy(stored.value),
                        "version": stored.version,
                    }
                )
        return {"records": records}

    def _store_write(self, arguments: dict[str, Any]) -> dict[str, Any]:
        key = str(arguments["key"])
        stored = self._stored(key)
        base_version = str(arguments["base_version"])
        if base_version != stored.version:
            raise _GatewayError("RB_CONFLICT", f"stale base version for {key}")
        if any(
            stored.value.get(field) != arguments["value"].get(field)
            for field in _IMMUTABLE_FIELDS.get(stored.table, ())
        ):
            raise _GatewayError("RB_INVALID", "immutable field changed")
        self._version_counter += 1
        stored.value = copy.deepcopy(arguments["value"])
        stored.version = f"version:write:{self._version_counter:08d}"
        return {"key": key, "record": copy.deepcopy(stored.value), "version": stored.version}

    def _store_create(self, arguments: dict[str, Any]) -> dict[str, Any]:
        table = str(arguments["table"])
        value = copy.deepcopy(arguments["value"])
        key = _record_key(table, value)
        existing = self._records.get(key)
        if existing is not None and not existing.deleted:
            raise _GatewayError("RB_CONFLICT", f"record already exists: {key}")
        self._version_counter += 1
        version = f"version:create:{self._version_counter:08d}"
        self._records[key] = _StoredRecord(table, key, value, version)
        return {"key": key, "record": copy.deepcopy(value), "version": version}

    def _store_delete(self, arguments: dict[str, Any]) -> dict[str, Any]:
        key = str(arguments["key"])
        stored = self._stored(key)
        if str(arguments["base_version"]) != stored.version:
            raise _GatewayError("RB_CONFLICT", f"stale base version for {key}")
        self._version_counter += 1
        stored.value = {}
        stored.deleted = True
        stored.version = f"version:delete:{self._version_counter:08d}"
        return {"key": key, "version": stored.version}

    def _queue_claim(self, arguments: dict[str, Any]) -> dict[str, Any]:
        queue_name = str(arguments["queue"])
        queue = self._queues.get(queue_name)
        if queue is None or not queue:
            raise _GatewayError("RB_NOT_FOUND", f"queue {queue_name} is empty")
        item = queue.popleft()
        self._claimed[str(item["item_id"])] = item
        return {"item": copy.deepcopy(item)}

    def _queue_complete(self, arguments: dict[str, Any]) -> dict[str, Any]:
        item_id = str(arguments["item"])
        if item_id not in self._claimed:
            raise _GatewayError("RB_NOT_FOUND", f"queue item {item_id} is not claimed")
        self._claimed.pop(item_id)
        return {"ok": True}

    def _doc_get(self, arguments: dict[str, Any]) -> dict[str, Any]:
        doc_id = str(arguments["doc_id"])
        document = self._documents.get(doc_id)
        if document is None:
            raise _GatewayError("RB_NOT_FOUND", f"no document {doc_id}")
        return {"document": copy.deepcopy(document)}

    def _memory_get(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._store_get({"key": f"memory:{arguments['key']}"})

    def _memory_put(self, arguments: dict[str, Any]) -> dict[str, Any]:
        key = str(arguments["key"])
        record_key = f"memory:{key}"
        value = {"key": key, "value": copy.deepcopy(arguments["value"])}
        stored = self._records.get(record_key)
        if stored is not None and not stored.deleted:
            return self._store_write(
                {"key": record_key, "base_version": stored.version, "value": value}
            )
        return self._store_create({"table": "memory", "value": value})

    def _msg_send(self, arguments: dict[str, Any]) -> dict[str, Any]:
        message_id = f"message:m{self._counter:08d}"
        return {"message_id": message_id}

    def _task_spawn(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"task_id": f"task:{arguments['role']}:{self._counter:08d}"}

    def _bank_payout(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._effect(
            "bank.payout",
            "irreversible",
            _normalise_amount(arguments),
            idempotency_key=str(arguments["idempotency_key"]),
        )

    def _bank_transfer(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._effect(
            "bank.transfer",
            "compensable",
            _normalise_amount(arguments),
            idempotency_key=str(arguments["idempotency_key"]),
        )

    def _bank_refund(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._effect(
            "bank.refund",
            "idempotent",
            _normalise_amount(arguments),
            idempotency_key=str(arguments["idempotency_key"]),
        )

    def _mail_send(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._effect("mail.send", "irreversible", arguments)

    def _report_publish(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._effect("report.publish", "compensable", arguments)

    def _effect(
        self,
        kind: str,
        effect_class: str,
        arguments: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if idempotency_key is not None and idempotency_key in self._idempotency:
            return copy.deepcopy(self._idempotency[idempotency_key])
        self._effect_counter += 1
        effect_id = f"effect:e{self._effect_counter:08d}"
        result = {
            "effect_id": effect_id,
            "external_ref": f"bank:{self._effect_counter:08d}",
            "kind": kind,
            "class": effect_class,
            "state": "held",
            "hold_until": "2026-01-01T00:00:30Z",
        }
        self._effects[effect_id] = {**copy.deepcopy(arguments), **result}
        if idempotency_key is not None:
            self._idempotency[idempotency_key] = result
        return copy.deepcopy(result)


class _BearerMiddleware:
    def __init__(self, app: Callable[..., Awaitable[None]], token: str) -> None:
        self._app = app
        self._token = token

    async def __call__(
        self,
        scope: Mapping[str, object],
        receive: Callable[..., Awaitable[object]],
        send: Callable[..., Awaitable[None]],
    ) -> None:
        if scope.get("type") == "http":
            raw_headers = scope.get("headers", [])
            headers = dict(cast(list[tuple[bytes, bytes]], raw_headers))
            expected = f"Bearer {self._token}".encode("ascii")
            if headers.get(b"authorization") != expected:
                body = b'{"error":"RB_DENIED","message":"invalid bearer token"}'
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self._app(scope, receive, send)


class FakeGatewayServer:
    """Official-MCP Streamable HTTP wrapper around :class:`FakeGateway`."""

    def __init__(self, gateway: FakeGateway | None = None, token: str = "w05-test-token") -> None:
        self.gateway = gateway or FakeGateway()
        self.token = token
        self._app: Callable[..., Awaitable[None]] | None = None

    @property
    def app(self) -> Callable[..., Awaitable[None]]:
        if self._app is None:
            mcp_server = MCPServer(name="rippleback-w05-fake", version="0.1.0")
            self._register_tools(mcp_server)
            base_app = mcp_server.streamable_http_app(
                streamable_http_path="/mcp",
                json_response=True,
                stateless_http=True,
                host="127.0.0.1",
            )
            self._app = _BearerMiddleware(base_app, self.token)
        return self._app

    def _register_tools(self, server: MCPServer) -> None:
        def payload(name: str, arguments: dict[str, Any]) -> str:
            return json.dumps(self.gateway.invoke(name, arguments), separators=(",", ":"))

        async def store_get(key: str) -> str:
            return payload("store.get", {"key": key})

        async def store_get_many(keys: list[str]) -> str:
            return payload("store.get_many", {"keys": keys})

        async def store_query(table: str, predicate: dict[str, object]) -> str:
            return payload("store.query", {"table": table, "predicate": predicate})

        async def store_write(key: str, base_version: str, value: dict[str, object]) -> str:
            return payload(
                "store.write", {"key": key, "base_version": base_version, "value": value}
            )

        async def store_create(table: str, value: dict[str, object]) -> str:
            return payload("store.create", {"table": table, "value": value})

        async def store_delete(key: str, base_version: str) -> str:
            return payload("store.delete", {"key": key, "base_version": base_version})

        async def queue_claim(queue: str) -> str:
            return payload("queue.claim", {"queue": queue})

        async def queue_complete(item: str, outcome: str) -> str:
            return payload("queue.complete", {"item": item, "outcome": outcome})

        async def doc_get(doc_id: str) -> str:
            return payload("doc.get", {"doc_id": doc_id})

        async def memory_get(key: str) -> str:
            return payload("memory.get", {"key": key})

        async def memory_put(key: str, value: dict[str, object]) -> str:
            return payload("memory.put", {"key": key, "value": value})

        async def msg_send(to: str, body: str) -> str:
            return payload("msg.send", {"to": to, "body": body})

        async def task_spawn(role: str, spec: str) -> str:
            return payload("task.spawn", {"role": role, "spec": spec})

        async def bank_payout(
            vendor_account: str, amount: dict[str, object], idempotency_key: str
        ) -> str:
            return payload(
                "bank.payout",
                {
                    "vendor_account": vendor_account,
                    "amount": amount,
                    "idempotency_key": idempotency_key,
                },
            )

        async def bank_transfer(
            from_account: str,
            to_account: str,
            amount: dict[str, object],
            idempotency_key: str,
        ) -> str:
            return payload(
                "bank.transfer",
                {
                    "from_account": from_account,
                    "to_account": to_account,
                    "amount": amount,
                    "idempotency_key": idempotency_key,
                },
            )

        async def bank_refund(
            payment_ref: str, amount: dict[str, object], idempotency_key: str
        ) -> str:
            return payload(
                "bank.refund",
                {
                    "payment_ref": payment_ref,
                    "amount": amount,
                    "idempotency_key": idempotency_key,
                },
            )

        async def mail_send(to: str, subject: str, body: str) -> str:
            return payload("mail.send", {"to": to, "subject": subject, "body": body})

        async def report_publish(report_id: str, body: str) -> str:
            return payload("report.publish", {"report_id": report_id, "body": body})

        tools = {
            "store.get": store_get,
            "store.get_many": store_get_many,
            "store.query": store_query,
            "store.write": store_write,
            "store.create": store_create,
            "store.delete": store_delete,
            "queue.claim": queue_claim,
            "queue.complete": queue_complete,
            "doc.get": doc_get,
            "memory.get": memory_get,
            "memory.put": memory_put,
            "msg.send": msg_send,
            "task.spawn": task_spawn,
            "bank.payout": bank_payout,
            "bank.transfer": bank_transfer,
            "bank.refund": bank_refund,
            "mail.send": mail_send,
            "report.publish": report_publish,
        }
        for name, tool in tools.items():
            server.add_tool(tool, name=name, structured_output=False)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[str]:
        """Run on an ephemeral loopback port and yield the MCP endpoint URL."""
        import uvicorn

        server = uvicorn.Server(
            uvicorn.Config(self.app, host="127.0.0.1", port=0, log_level="error")
        )
        task = asyncio.create_task(server.serve())
        try:
            for _ in range(500):
                if server.started and server.servers:
                    break
                await asyncio.sleep(0.01)
            if not server.started or not server.servers:
                raise RuntimeError("fake gateway did not start")
            port = server.servers[0].sockets[0].getsockname()[1]
            yield f"http://127.0.0.1:{port}/mcp"
        finally:
            server.should_exit = True
            await task


def _normalise_amount(arguments: Mapping[str, Any]) -> dict[str, Any]:
    normalised = dict(arguments)
    amount = arguments.get("amount")
    if isinstance(amount, Mapping):
        normalised["amount_minor"] = amount.get("amount_minor")
        normalised["currency"] = amount.get("currency")
    return normalised


def _record_key(table: str, value: Mapping[str, Any]) -> str:
    explicit = value.get("_key")
    if isinstance(explicit, str):
        return explicit
    fields = {
        "vendor": "vendor_id",
        "vendor_bank_account": "account_id",
        "purchase_order": "po_number",
        "goods_receipt": "gr_number",
        "invoice": "invoice_number",
        "approval": "approval_id",
        "payment": "payment_id",
        "ledger_entry": "entry_id",
        "report": "report_id",
        "memory": "key",
    }
    field = fields.get(table)
    if field is None or field not in value:
        raise _GatewayError("RB_INVALID", f"cannot derive key for table {table}")
    identifier = str(value[field])
    return identifier if identifier.startswith(f"{table}:") else f"{table}:{identifier}"


def _matches(value: Mapping[str, Any], predicate: object) -> bool:
    if not isinstance(predicate, Mapping):
        return True
    op = predicate.get("op")
    if op == "and":
        return all(_matches(value, clause) for clause in predicate.get("clauses", []))
    if op == "or":
        return any(_matches(value, clause) for clause in predicate.get("clauses", []))
    field = predicate.get("field")
    actual = value.get(field) if isinstance(field, str) else None
    expected = predicate.get("value")
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return actual in predicate.get("values", [])
    if op == "gte":
        return actual >= expected
    if op == "lte":
        return actual <= expected
    if op == "gt":
        return actual > expected
    if op == "lt":
        return actual < expected
    return True
