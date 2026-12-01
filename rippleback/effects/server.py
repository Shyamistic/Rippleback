"""The effect tool server behind the gateway: effect tools and messages, over the outbox.

Agents never reach the bank. `bank.payout` and `bank.transfer` submit to the outbox, which holds an
effect until its window ends (tools.md section 6), and answer with the effect id and the hold. Each
accepted submission is one `effect_submit` event in the Rippleback block of the result, so the
gateway, the only writer of events (A4), logs it with the call. A repeated idempotency key returns
the first effect and logs nothing, so one key is never two `effect_submit` events (check 6).
`msg.send` and `task.spawn` log their `msg_send` and `spawn` events the same way.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, Literal, cast

import anyio.to_thread
import mcp_types as types
from mcp.server import Server, ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .clock import format_timestamp
from .outbox import (
    EffectConflictError,
    EffectError,
    EffectNotFoundError,
    EffectRecord,
    Outbox,
)

_STRING = {"type": "string"}
_INT = {"type": "integer"}
_MONEY = {
    "type": "object",
    "properties": {"amount_minor": _INT, "currency": _STRING},
    "required": ["amount_minor", "currency"],
}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}


TOOLS = [
    types.Tool(
        name="bank.payout",
        description="Pay a vendor account. `amount` is a money object (tools.md section 6); "
        "the flat `amount_minor` and `currency` form is accepted too.",
        input_schema=_schema(
            {
                "vendor_account": _STRING,
                "amount": _MONEY,
                "amount_minor": _INT,
                "currency": _STRING,
                "idempotency_key": _STRING,
            },
            ["vendor_account", "idempotency_key"],
        ),
    ),
    types.Tool(
        name="bank.transfer",
        input_schema=_schema(
            {
                "from_account": _STRING,
                "to_account": _STRING,
                "amount_minor": _INT,
                "currency": _STRING,
                "idempotency_key": _STRING,
            },
            ["from_account", "to_account", "amount_minor", "currency", "idempotency_key"],
        ),
    ),
    types.Tool(
        name="mail.send",
        input_schema=_schema(
            {"to": _STRING, "subject": _STRING, "body": _STRING, "idempotency_key": _STRING},
            ["to", "subject", "body"],
        ),
    ),
    types.Tool(
        name="report.publish",
        input_schema=_schema(
            {"report_id": _STRING, "body": _STRING, "idempotency_key": _STRING},
            ["report_id", "body"],
        ),
    ),
    types.Tool(
        name="msg.send",
        input_schema=_schema({"to": _STRING, "body": _STRING}, ["to", "body"]),
    ),
    types.Tool(
        name="task.spawn",
        input_schema=_schema({"role": _STRING, "spec": {"type": "object"}}, ["role"]),
    ),
]


class EffectsServer:
    """Effect and message tools as an MCP server, in the shape the gateway captures."""

    def __init__(
        self,
        outbox: Outbox,
        *,
        pay_hold: timedelta | None = timedelta(seconds=60),
        mail_hold: timedelta | None = timedelta(seconds=60),
        allowed_hosts: Sequence[str] | None = None,
    ) -> None:
        self.outbox = outbox
        self._pay_hold = pay_hold
        self._mail_hold = mail_hold
        self._lock = threading.Lock()
        self._by_key: dict[str, str] = {}
        self._n = {"effect": 0, "message": 0, "task": 0}
        for entry in outbox.outbox_log():  # a persistent outbox: carry on after its last effect id
            match = re.fullmatch(r"e_(\d+)", str(entry["effect_id"]))
            if match:
                self._n["effect"] = max(self._n["effect"], int(match.group(1)))
        self.methods: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
            "bank.payout": self._payout,
            "bank.transfer": self._transfer,
            "mail.send": self._mail,
            "report.publish": self._report,
            "msg.send": self._msg_send,
            "task.spawn": self._spawn,
        }
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=bool(allowed_hosts),
            allowed_hosts=list(allowed_hosts or []),
        )
        self.server: Server[Any] = Server(
            "rippleback-effects",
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
        self.app.router.routes.extend(admin_routes(outbox))

    async def _list_tools(
        self, ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def _call_tool(
        self, ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return await anyio.to_thread.run_sync(self.call, params.name, dict(params.arguments or {}))

    @asynccontextmanager
    async def running(self) -> AsyncIterator[EffectsServer]:
        async with self.server.session_manager.run():
            yield self

    def call(self, name: str, arguments: Mapping[str, Any]) -> types.CallToolResult:
        method = self.methods.get(name)
        if method is None:
            return _error("RB_INVALID", f"no tool {name}")
        try:
            payload, events, effects = self._run(method, arguments)
        except EffectConflictError as error:
            return _error("RB_CONFLICT", str(error))
        except (EffectError, KeyError, TypeError, ValueError) as error:
            return _error("RB_INVALID", str(error))
        block = {"reads": [], "writes": [], "effects": effects, "events": events}
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(payload, sort_keys=True))],
            structured_content=payload,
            _meta={"rippleback": block},
        )

    def _run(
        self, method: Callable[[Mapping[str, Any]], dict[str, Any]], arguments: Mapping[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
        with self._lock:
            result = method(arguments)
        events = cast("list[dict[str, Any]]", result.pop("_events", []))
        effects = cast("list[str]", result.pop("_effects", []))
        return result, events, effects

    def _mint(self, kind: Literal["effect", "message", "task"]) -> str:
        self._n[kind] += 1
        return f"{kind[0]}_{self._n[kind]}"

    def _submit(
        self,
        kind: str,
        payload: dict[str, Any],
        key: str,
        effect_class: Literal["irreversible", "compensable"],
        hold: timedelta | None,
    ) -> dict[str, Any]:
        known = self._by_key.get(key)
        if known is not None:
            return self._answer(self.outbox.get(known), new=False)
        minted = self._mint("effect")
        while True:
            try:
                record = self.outbox.submit_record(
                    kind=kind,
                    payload=payload,
                    idempotency_key=key,
                    effect_class=effect_class,
                    hold_for=hold,
                    effect_id=minted,
                )
                break
            except EffectConflictError as error:
                # A persistent outbox can hold ids from before this process started.
                if "effect_id" not in str(error):
                    raise
                minted = self._mint("effect")
        self._by_key[key] = record.effect_id
        if record.effect_id != minted:  # the outbox already held this key: a replay
            return self._answer(record, new=False)
        ref = f"effect:{record.effect_id}"
        event: dict[str, Any] = {
            "kind": "effect_submit",
            "payload": {
                "effect": ref,
                "kind": kind,
                "class": effect_class,
                "idempotency_key": key,
                "args_hash": hashlib.sha256(
                    json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
                "hold_until": format_timestamp(record.hold_until) if record.hold_until else None,
                **{name: payload[name] for name in ("amount_minor", "currency") if name in payload},
            },
        }
        return {**self._answer(record, new=True), "_events": [event], "_effects": [ref]}

    @staticmethod
    def _answer(record: EffectRecord, *, new: bool) -> dict[str, Any]:
        return {
            "effect_id": record.effect_id,
            "effect": f"effect:{record.effect_id}",
            "held": record.held,
            "external_ref": record.external_ref,
            "hold_until": format_timestamp(record.hold_until) if record.hold_until else None,
            "replayed": not new,
        }

    def _payout(self, a: Mapping[str, Any]) -> dict[str, Any]:
        money = a["amount"] if isinstance(a.get("amount"), Mapping) else a
        payload = {
            "vendor_account": str(a["vendor_account"]),
            "amount_minor": int(money["amount_minor"]),
            "currency": str(money["currency"]),
        }
        return self._submit(
            "bank.payout", payload, str(a["idempotency_key"]), "irreversible", self._pay_hold
        )

    def _transfer(self, a: Mapping[str, Any]) -> dict[str, Any]:
        payload = {
            "from_account": str(a["from_account"]),
            "to_account": str(a["to_account"]),
            "amount_minor": int(a["amount_minor"]),
            "currency": str(a["currency"]),
        }
        return self._submit(
            "bank.transfer", payload, str(a["idempotency_key"]), "compensable", None
        )

    def _mail(self, a: Mapping[str, Any]) -> dict[str, Any]:
        payload = {"to": str(a["to"]), "subject": str(a["subject"]), "body": str(a["body"])}
        digest = hashlib.sha256("\0".join(payload.values()).encode()).hexdigest()[:32]
        key = str(a.get("idempotency_key") or f"mail:{digest}")
        return self._submit("mail.send", payload, key, "irreversible", self._mail_hold)

    def _report(self, a: Mapping[str, Any]) -> dict[str, Any]:
        payload = {"report_id": str(a["report_id"]), "body": str(a["body"])}
        key = str(a.get("idempotency_key") or f"report:{payload['report_id']}")
        return self._submit("report.publish", payload, key, "compensable", None)

    def _msg_send(self, a: Mapping[str, Any]) -> dict[str, Any]:
        message = f"message:{self._mint('message')}"
        event = {
            "kind": "msg_send",
            "payload": {
                "message": message,
                "to_agent": str(a["to"]),
                "payload_hash": hashlib.sha256(str(a["body"]).encode()).hexdigest(),
                "protocol": "mcp_msg",
            },
        }
        return {"message_id": message, "_events": [event]}

    def _spawn(self, a: Mapping[str, Any]) -> dict[str, Any]:
        child = f"task:{self._mint('task')}_spawned"
        event = {
            "kind": "spawn",
            "payload": {"child_task": child, "from_message": None, "role": str(a["role"])},
        }
        return {"task_id": child, "_events": [event]}


def admin_routes(outbox: Outbox) -> list[Route]:
    """The outbox's admin surface, for the gateway only (the service is on data_net).

    The gateway decides which due effects may go (its fence and ladder), calls `release_due` with
    the ones to keep back, and logs each `effect_release` itself: it is the only writer of events
    (A4). Repair reads, cancels and compensates effects through the same routes.
    """

    async def run(work: Callable[[], Any]) -> JSONResponse:
        try:
            return JSONResponse(await anyio.to_thread.run_sync(work))
        except EffectNotFoundError as error:
            return JSONResponse({"error": "not_found", "message": str(error)}, 404)
        except EffectConflictError as error:
            return JSONResponse({"error": "conflict", "message": str(error)}, 409)
        except EffectError as error:
            return JSONResponse({"error": "effect_error", "message": str(error)}, 502)

    async def one(request: Request) -> JSONResponse:
        effect_id = request.path_params["effect_id"]
        return await run(lambda: outbox.get(effect_id).as_dict())

    async def pending(request: Request) -> JSONResponse:
        return await run(lambda: {"effects": [r.as_dict() for r in outbox.pending()]})

    async def release_due(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        blocked = {str(x) for x in body.get("blocked", [])}
        return await run(
            lambda: {
                "released": [
                    r.as_dict()
                    for r in outbox.release_due(lambda rec: rec.effect_id not in blocked)
                ]
            }
        )

    async def cancel(request: Request) -> JSONResponse:
        effect_id = request.path_params["effect_id"]
        return await run(lambda: outbox.cancel(effect_id).as_dict())

    async def compensate(request: Request) -> JSONResponse:
        effect_id = request.path_params["effect_id"]
        body = await request.json() if await request.body() else {}
        key = body.get("idempotency_key")
        return await run(lambda: outbox.compensate(effect_id, key).as_dict())

    return [
        Route("/admin/effects/{effect_id}", one, methods=["GET"]),
        Route("/admin/pending", pending, methods=["GET"]),
        Route("/admin/release_due", release_due, methods=["POST"]),
        Route("/admin/effects/{effect_id}/cancel", cancel, methods=["POST"]),
        Route("/admin/effects/{effect_id}/compensate", compensate, methods=["POST"]),
    ]


def _error(code: str, message: str) -> types.CallToolResult:
    payload = {"error": code, "message": message}
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, sort_keys=True))],
        structured_content=payload,
        is_error=True,
        _meta={"rippleback": {"reads": [], "writes": [], "events": []}},
    )


__all__ = ["TOOLS", "EffectsServer"]
