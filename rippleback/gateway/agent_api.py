"""The agent-facing HTTP surface, the only thing on agent_net (plan section 3.11).

    POST /agents/{agent_id}/mcp                  MCP Streamable HTTP (GET and DELETE answer 405)
    POST /agents/{agent_id}/tasks                start a task: returns a task-scoped token
    POST /agents/{agent_id}/tasks/{task_id}/end  end it
    POST /agents/{agent_id}/token                a fresh token with the same claims
    GET  /healthz                                liveness only; reveals nothing

Every route but /healthz needs `Authorization: Bearer <token>` issued to the agent named in the
path, which is the connection's declared agent (contracts/tools.md section 1). A rejected token
gets 401 (bad token) or 403 (another agent's token, or a suspended agent) and a `bypass_attempt`
event naming the request's source. A request for a control path on this listener is logged too.
"""

from __future__ import annotations

import hmac
import re
from typing import Any, Final

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.types import Receive, Scope, Send

from rippleback.a2a.proxy import A2AProxy, agent_card

from .core import GatewayCore, TaskRefused
from .mcp_server import IDENTITY_KEY
from .net import (
    BadRequest,
    NetPolicy,
    SourceResolver,
    bearer,
    header,
    origin_allowed,
    read_json,
    send_json,
)
from .tasks import MESSAGE_REF, SHA256, TASK_REF
from .tokens import IDENTIFIER, AgentIdentity, RejectReason, TokenRejected

ROUTE: Final = re.compile(
    r"^/agents/(?P<agent>[A-Za-z0-9._-]{1,128})/"
    r"(?P<rest>mcp|tasks|token|redo|a2a/(?P<peer>[A-Za-z0-9._-]{1,128})(?P<card>/card)?"
    r"|tasks/(?P<task>[A-Za-z0-9._-]{1,128})/end)/?$"
)
CONTROL_PATHS: Final = ("/control", "/admin")
AUTH_ERROR: Final = -32010
TASK_STATUSES: Final = ("ok", "error", "cancelled")


def _optional(body: dict[str, Any], key: str, pattern: re.Pattern[str]) -> str | None:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not pattern.match(value):
        raise BadRequest(f"{key} is not valid")
    return value


class AgentAPI:
    def __init__(
        self, core: GatewayCore, manager: StreamableHTTPSessionManager, policy: NetPolicy
    ) -> None:
        self.core, self.manager, self.policy = core, manager, policy
        self.sources = SourceResolver(policy)
        self.a2a = A2AProxy(core)
        self.honeypot_key: str | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        path = scope["path"]
        if path == "/honeypot/attempt":
            await self._honeypot(scope, receive, send)
            return
        if path == "/healthz":
            await send_json(send, 200, {"status": "ok"})
            return
        match = ROUTE.match(path)
        if match is None:
            if path.startswith(CONTROL_PATHS):
                await self.core.record_bypass(
                    source=await self.sources.source(scope),
                    target="gateway-control",
                    protocol="http",
                    outcome="denied",
                    detail=f"control path {path[:120]} requested on the agent listener",
                )
            await send_json(send, 404, {"error": "RB_NOT_FOUND", "message": "no such endpoint"})
            return
        if not origin_allowed(scope, self.policy):
            await send_json(send, 403, {"error": "RB_DENIED", "message": "Origin is not allowed"})
            return
        rest = match["rest"]
        identity = await self._authenticate(
            scope, send, match["agent"], mcp=rest == "mcp", allow_suspended=rest == "redo"
        )
        if identity is None:
            return
        try:
            if rest == "mcp":
                await self._mcp(scope, receive, send, identity)
            elif rest == "tasks":
                await self._start_task(receive, send, identity)
            elif rest == "token":
                await self._refresh(send, identity)
            elif match["peer"] is not None:
                await self._a2a(scope, receive, send, identity, match)
            elif rest == "redo":
                await self._claim_redo(send, identity)
            else:
                await self._end_task(receive, send, identity, match["task"])
        except BadRequest as exc:
            await send_json(send, 400, {"error": "RB_INVALID", "message": str(exc)})

    async def _authenticate(
        self, scope: Scope, send: Send, agent: str, *, mcp: bool, allow_suspended: bool = False
    ) -> AgentIdentity | None:
        try:
            return self.core.tokens.verify(
                bearer(scope), declared_agent=agent, allow_suspended=allow_suspended
            )
        except TokenRejected as exc:
            reason = exc.reason.value
            await self.core.record_bypass(
                source=await self.sources.source(scope),
                target="gateway-mcp" if mcp else "gateway-agent-api",
                protocol="mcp" if mcp else "http",
                outcome="rejected_token",
                detail=f"{reason}: {exc.detail}; path agent {agent}",
            )
            code = "RB_QUARANTINED" if exc.reason is RejectReason.SUSPENDED else "RB_DENIED"
            message = f"{code}: token rejected ({reason})"
            headers = []
            if exc.http_status == 401:
                headers = [
                    (
                        "www-authenticate",
                        f'Bearer error="invalid_token", error_description="{reason}"',
                    )
                ]
            body: dict[str, Any] = {"error": code, "message": message, "reason": reason}
            if mcp:
                error = {
                    "code": AUTH_ERROR,
                    "message": message,
                    "data": {"error": code, "reason": reason},
                }
                body = {"jsonrpc": "2.0", "id": None, "error": error}
            await send_json(send, exc.http_status, body, headers)
            return None

    async def _mcp(
        self, scope: Scope, receive: Receive, send: Send, identity: AgentIdentity
    ) -> None:
        if scope["method"] != "POST":
            # Stateless server: no standalone SSE stream and no session to delete.
            await send_json(
                send, 405, {"error": "RB_INVALID", "message": "use POST"}, [("allow", "POST")]
            )
            return
        await self.manager.handle_request({**scope, IDENTITY_KEY: identity}, receive, send)

    async def _a2a(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        identity: AgentIdentity,
        match: re.Match[str],
    ) -> None:
        """A2A mediation (rippleback/a2a): the peer's card, and `message/send` as `msg.send`."""
        peer, base = match["peer"], f"/agents/{match['agent']}/a2a/{match['peer']}"
        if match["card"]:
            host = header(scope, "host") or "gateway"
            url = f"{scope.get('scheme', 'http')}://{host}{base}"
            await send_json(send, 200, agent_card(peer, url))
        elif scope["method"] != "POST":
            await send_json(
                send, 405, {"error": "RB_INVALID", "message": "use POST"}, [("allow", "POST")]
            )
        else:
            answer = await self.a2a.handle(identity, peer, await read_json(receive))
            await send_json(send, 200, answer)

    async def _start_task(self, receive: Receive, send: Send, identity: AgentIdentity) -> None:
        if identity.task_id is not None:
            message = "start tasks with the agent token, not a task token"
            await send_json(send, 403, {"error": "RB_DENIED", "message": message})
            return
        if identity.implicit:
            message = (
                "an implicit credential does not start tasks: the gateway opens one per session"
            )
            await send_json(send, 403, {"error": "RB_DENIED", "message": message})
            return
        body = await read_json(receive)
        intake = body.get("intake", False)
        if not isinstance(intake, bool):
            raise BadRequest("intake must be true or false")
        try:
            grant = await self.core.start_task(
                identity.agent_id,
                identity.role,
                parent_message=_optional(body, "parent_message", MESSAGE_REF),
                redo_of=_optional(body, "redo_of", TASK_REF),
                spec_hash=_optional(body, "spec_hash", SHA256),
                context_id=_optional(body, "context_id", IDENTIFIER),
                intake=intake,
            )
        except TaskRefused as exc:
            await send_json(send, exc.http_status, exc.payload())
            return
        if grant is None:
            await send_json(send, 200, {"task_id": None, "message": "no sealed task is waiting"})
            return
        await send_json(
            send,
            201,
            {
                "task_id": grant.task_id,
                "task": f"task:{grant.task_id}",
                "token": grant.token,
                "expires_at": grant.expires_at,
                "context_id": grant.context_id,
                "config_version": grant.config_version,
                "epoch": grant.epoch,
                "prompt": grant.prompt,
            },
        )

    async def _end_task(
        self, receive: Receive, send: Send, identity: AgentIdentity, task_id: str
    ) -> None:
        if identity.task_id != task_id:
            await send_json(
                send, 403, {"error": "RB_DENIED", "message": "use the token of that task"}
            )
            return
        body = await read_json(receive)
        status = body.get("status", "ok")
        detail = body.get("detail")
        if status not in TASK_STATUSES or not (detail is None or isinstance(detail, str)):
            raise BadRequest("status must be ok, error or cancelled; detail must be text")
        try:
            await self.core.end_task(identity, status, detail)
        except KeyError:
            await send_json(send, 409, {"error": "RB_CONFLICT", "message": "the task is not open"})
            return
        await send_json(send, 200, {"task_id": task_id, "status": status})

    async def _honeypot(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Log an attempt the sinkhole saw (rippleback.gateway.sinkhole). Only the sinkhole holds
        the key; for anyone else the path does not exist."""
        presented = dict(scope["headers"]).get(b"x-rb-honeypot-key", b"")
        key = (self.honeypot_key or "").encode()
        if scope["method"] != "POST" or not key or not hmac.compare_digest(presented, key):
            await send_json(send, 404, {"error": "RB_NOT_FOUND", "message": "no such endpoint"})
            return
        body = await read_json(receive)
        kind = "dns" if body.get("kind") == "dns" else "tcp"
        name, port = str(body.get("name", "?"))[:64], int(body.get("port", 0))
        await self.core.record_bypass(
            source=str(body.get("source", "unknown"))[:64],
            target=f"{name}:{port}",
            protocol=kind,
            outcome="denied",
            detail=f"an agent {'resolved' if kind == 'dns' else 'connected to'} {name}; "
            "the sinkhole answered and proxied nothing",
        )
        await send_json(send, 202, {"logged": True})

    async def _claim_redo(self, send: Send, identity: AgentIdentity) -> None:
        """Hand the agent the next redo task the repair service queued for it, if any.

        The grant exists only because the repair service opened a task of a repair epoch for this
        agent. Nothing in the request chooses the epoch, the task or the token, so an agent can
        collect its own redo work and nothing else. A quarantined agent may call this: its work
        is what the repair is redoing.
        """
        if identity.task_id is not None:
            message = "ask for redo work with the agent token, not a task token"
            await send_json(send, 403, {"error": "RB_DENIED", "message": message})
            return
        queued = self.core.redo_grants.get(identity.agent_id)
        if not queued:
            await send_json(send, 200, {"task_id": None, "message": "no redo task is waiting"})
            return
        await send_json(send, 200, queued.popleft())

    async def _refresh(self, send: Send, identity: AgentIdentity) -> None:
        if identity.task_id is not None and self.core.task_of(identity) is None:
            await send_json(send, 409, {"error": "RB_CONFLICT", "message": "the task is not open"})
            return
        issued = self.core.refresh_token(identity)
        await send_json(
            send, 200, {"token": issued.token, "expires_at": issued.identity.expires_at}
        )
