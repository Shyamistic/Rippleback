"""Containment on the gateway's control API (contracts/tools.md section 7, ops_mcp.md section 5).

Handlers return `(status, body)` and the control API wraps them, so they share its bearer check,
its idempotency-key cache and its error envelope. Every operation is also idempotent on its own:
quarantining a quarantined agent answers 200 with the same body, and the capability, hold and
halt operations say whether they changed anything (`"changed": false` on a repeat).

    GET  /containment                          ladder, quarantined and frozen agents, fences
    POST /agents/{agent_id}/quarantine         {reason?}
    POST /agents/{agent_id}/freeze             {reason?}
    POST /agents/{agent_id}/release            409 while an open fence covers the agent's work
    POST /capabilities/freeze                  {tool?, effect_class?, agent_id?}
    POST /capabilities/unfreeze                same body
    POST /holds                                {task_id, tool?}
    POST /holds/release                        same body
    POST /halt  and  POST /resume
    GET  /incidents/{incident_id}/fence
    POST /incidents/{incident_id}/fence        {roots: [obj_ref], agent_id?, since_seq?}
    POST /incidents/{incident_id}/fence/release
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request
from starlette.routing import Route

from rippleback.closure import InvalidRefError, UnresolvedRootError
from rippleback.closure.refs import check_id, check_ref
from rippleback.gateway.net import BadRequest

from .fence import FenceError
from .ladder import Capability
from .service import AgentOutcome, Containment, ReleaseRefused

Outcome = tuple[int, dict[str, Any]]
GetHandler = Callable[[Request], Awaitable[Outcome]]
PostHandler = Callable[[Request, dict[str, Any]], Awaitable[Outcome]]
Wrap = Callable[[Any], Any]

_NO_AGENT = "no agent with that id; GET /control/v1/agents lists them"


def _text(body: dict[str, Any], key: str) -> str | None:
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        raise BadRequest(f"{key} must be text")
    return value


def _ident(body: dict[str, Any], key: str, *, required: bool = False) -> str | None:
    value = body.get(key)
    if value is None and not required:
        return None
    try:
        return check_id(value)
    except InvalidRefError as exc:
        raise BadRequest(f"{key} must match [A-Za-z0-9._-]{{1,128}}") from exc


def _agent_body(outcome: AgentOutcome, task_key: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ref": f"agent:{outcome.agent_id}",
        "state": outcome.state,
        task_key: outcome.tasks,
    }
    if outcome.incident_ids:
        body["incident_id"] = outcome.incident_ids[0]
        body["incident_ids"] = outcome.incident_ids
    return body


class ContainmentControl:
    def __init__(self, containment: Containment) -> None:
        self.c = containment

    def routes(self, prefix: str, get: Wrap, post: Wrap) -> list[Route]:
        def r(path: str, handler: GetHandler | PostHandler, method: str) -> Route:
            wrap = get if method == "GET" else post
            return Route(f"{prefix}{path}", wrap(handler), methods=[method])

        return [
            r("/containment", self.state, "GET"),
            r("/agents/{agent_id}/quarantine", self.quarantine, "POST"),
            r("/agents/{agent_id}/freeze", self.freeze_agent, "POST"),
            r("/agents/{agent_id}/release", self.release, "POST"),
            r("/capabilities/freeze", self.freeze, "POST"),
            r("/capabilities/unfreeze", self.unfreeze, "POST"),
            r("/holds", self.hold, "POST"),
            r("/holds/release", self.unhold, "POST"),
            r("/halt", self.halt, "POST"),
            r("/resume", self.resume, "POST"),
            r("/incidents/{incident_id}/fence", self.fence, "GET"),
            r("/incidents/{incident_id}/fence", self.install, "POST"),
            r("/incidents/{incident_id}/fence/release", self.release_fence, "POST"),
        ]

    def _agent(self, request: Request) -> str | None:
        agent_id = str(request.path_params["agent_id"])
        return agent_id if agent_id in self.c.core.agents else None

    # ----- per agent ---------------------------------------------------------------------------

    async def state(self, request: Request) -> Outcome:
        return 200, self.c.describe()

    async def quarantine(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = self._agent(request)
        if agent_id is None:
            return 404, {"error": "not_found", "message": _NO_AGENT}
        outcome = await self.c.quarantine(agent_id, _text(body, "reason"))
        return 200, _agent_body(outcome, "paused_tasks")

    async def freeze_agent(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = self._agent(request)
        if agent_id is None:
            return 404, {"error": "not_found", "message": _NO_AGENT}
        outcome = await self.c.freeze_agent(agent_id, _text(body, "reason"))
        return 200, _agent_body(outcome, "held_tasks")

    async def release(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = self._agent(request)
        if agent_id is None:
            return 404, {"error": "not_found", "message": _NO_AGENT}
        try:
            outcome = await self.c.release_agent(agent_id)
        except ReleaseRefused as refused:
            return 409, {
                "error": "conflict",
                "message": str(refused),
                "ref": f"agent:{agent_id}",
                "state": self.c.agent_state(agent_id),
                "incident_ids": refused.incident_ids,
            }
        return 200, _agent_body(outcome, "resumed_tasks")

    # ----- capabilities, holds and halt --------------------------------------------------------

    def _capability(self, body: dict[str, Any]) -> Capability:
        cap = Capability(
            tool=_text(body, "tool"),
            effect_class=_text(body, "effect_class"),
            agent_id=_ident(body, "agent_id"),
        )
        if cap == Capability():
            raise BadRequest("name a tool, an effect_class or an agent_id; halt stops everything")
        return cap

    async def freeze(self, request: Request, body: dict[str, Any]) -> Outcome:
        cap = self._capability(body)
        changed = await self.c.freeze(cap)
        return 200, {"capability": cap.describe(), "state": "frozen", "changed": changed}

    async def unfreeze(self, request: Request, body: dict[str, Any]) -> Outcome:
        cap = self._capability(body)
        changed = await self.c.unfreeze(cap)
        return 200, {"capability": cap.describe(), "state": "running", "changed": changed}

    def _hold(self, body: dict[str, Any]) -> tuple[str, str | None]:
        raw = body.get("task_id")
        task_id = _ident(
            {"task_id": raw.removeprefix("task:") if isinstance(raw, str) else raw},
            "task_id",
            required=True,
        )
        assert task_id is not None
        return task_id, _text(body, "tool")

    async def hold(self, request: Request, body: dict[str, Any]) -> Outcome:
        task_id, tool = self._hold(body)
        changed = await self.c.hold(task_id, tool)
        return 200, {"task": f"task:{task_id}", "tool": tool, "state": "held", "changed": changed}

    async def unhold(self, request: Request, body: dict[str, Any]) -> Outcome:
        task_id, tool = self._hold(body)
        changed = await self.c.unhold(task_id, tool)
        return 200, {
            "task": f"task:{task_id}",
            "tool": tool,
            "state": "running",
            "changed": changed,
        }

    async def halt(self, request: Request, body: dict[str, Any]) -> Outcome:
        changed = await self.c.halt()
        return 200, {"halted": True, "changed": changed}

    async def resume(self, request: Request, body: dict[str, Any]) -> Outcome:
        changed = await self.c.resume()
        return 200, {"halted": False, "changed": changed}

    # ----- fences ------------------------------------------------------------------------------

    async def fence(self, request: Request) -> Outcome:
        fence = self.c.fences.fences.get(str(request.path_params["incident_id"]))
        if fence is None:
            return 404, {"error": "not_found", "message": "that incident has no fence"}
        return 200, fence.describe()

    async def install(self, request: Request, body: dict[str, Any]) -> Outcome:
        incident_id = str(request.path_params["incident_id"])
        roots, agent_id = body.get("roots", []), _ident(body, "agent_id")
        since = body.get("since_seq")
        if not isinstance(roots, list):
            raise BadRequest("roots must be a list of object references")
        if since is not None and (not isinstance(since, int) or since < 1):
            raise BadRequest("since_seq must be a positive integer")
        try:
            check_id(incident_id)
            refs = [check_ref(root) for root in roots]
        except InvalidRefError as exc:
            raise BadRequest(str(exc)) from exc
        if not refs and agent_id is None:
            raise BadRequest("give roots, or an agent_id to fence the damage rooted at that agent")
        before = self.c.fences.fences.get(incident_id)
        open_before = before is not None and before.open
        try:
            if agent_id is not None:
                fence = await self.c.fence_agent(incident_id, agent_id, since_seq=since)
                if refs:
                    fence = await self.c.install_fence(incident_id, refs)
            else:
                fence = await self.c.install_fence(incident_id, refs)
        except UnresolvedRootError as exc:
            return 422, {"error": "invalid_input", "message": str(exc), "code": exc.code}
        except FenceError as exc:
            return 409, {"error": "conflict", "message": str(exc)}
        return (200 if open_before else 201), fence.describe()

    async def release_fence(self, request: Request, body: dict[str, Any]) -> Outcome:
        try:
            fence, changed = await self.c.release_fence(str(request.path_params["incident_id"]))
        except FenceError as exc:
            return 404, {"error": "not_found", "message": str(exc)}
        return 200, {**fence.describe(), "changed": changed}
