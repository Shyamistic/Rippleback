"""The control API: the gateway's admin surface (contracts/tools.md section 7), for the ops MCP
server (W29), the harness and operators. It listens on its own address, which in the compose stack
is the gateway's address on ops_net, a network no agent joins. Every request needs
`Authorization: Bearer <RB_CONTROL_TOKEN>`; a request without it is answered 401 and logged as a
`bypass_attempt`. Every action is written to the structured log. See CONTROL_API.md.
"""

from __future__ import annotations

import hmac
import logging
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Final

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from rippleback.contain.control import ContainmentControl

from . import action_log, control_incidents
from .control_ops import IncidentReads, LedgerIndex, OpsRoutes
from .core import GatewayCore, TaskRefused
from .net import BadRequest, NetPolicy, SourceResolver, bearer, read_json, send_json
from .registry import EffectClass, Risk, ToolClass
from .tasks import MESSAGE_REF, SHA256, TASK_REF
from .tokens import IDENTIFIER, MAX_LIFETIME_SECONDS
from .upstream import UpstreamConfig, UpstreamError

if TYPE_CHECKING:
    from rippleback.repair.service import RepairService

logger = logging.getLogger(__name__)
PREFIX: Final = "/control/v1"
MAX_PROMPT: Final = 64 * 1024
Outcome = tuple[int, dict[str, Any]]


def _fail(status: int, error: str, message: str) -> Outcome:
    return status, {"error": error, "message": message}


def _ident(body: dict[str, Any], key: str, *, required: bool = False) -> str | None:
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not IDENTIFIER.match(value):
        raise BadRequest(f"{key} must match [A-Za-z0-9._-]{{1,128}}")
    return value


def _match(body: dict[str, Any], key: str, pattern: re.Pattern[str]) -> str | None:
    value = body.get(key)
    if value is not None and (not isinstance(value, str) or not pattern.match(value)):
        raise BadRequest(f"{key} is not valid")
    return value


def _ttl(body: dict[str, Any]) -> int | None:
    ttl = body.get("ttl_seconds")
    if ttl is not None and (not isinstance(ttl, int) or not 0 < ttl <= MAX_LIFETIME_SECONDS):
        raise BadRequest(f"ttl_seconds must be an integer in 1..{MAX_LIFETIME_SECONDS}")
    return ttl


class ControlAPI:
    def __init__(self, core: GatewayCore, policy: NetPolicy, token: str | None) -> None:
        self.core = core
        self._token = token.encode("utf-8") if token else None
        self._sources = SourceResolver(policy)
        self._done: OrderedDict[tuple[str, str], Outcome] = OrderedDict()
        self.repair: RepairService | None = None
        routes = [
            Route(f"{PREFIX}/health", self._get(self.health), methods=["GET"]),
            Route(f"{PREFIX}/agents", self._get(self.agents), methods=["GET"]),
            Route(f"{PREFIX}/events", self._get(self.events), methods=["GET"]),
            Route(f"{PREFIX}/tools", self._get(self.tools), methods=["GET"]),
            Route(
                f"{PREFIX}/sealed-tasks/{{task_id}}", self._get(self.sealed_status), methods=["GET"]
            ),
            Route(f"{PREFIX}/tokens", self._post(self.issue_token), methods=["POST"]),
            Route(f"{PREFIX}/sealed-tasks", self._post(self.submit), methods=["POST"]),
            Route(
                f"{PREFIX}/agents/{{agent_id}}/tasks", self._post(self.start_task), methods=["POST"]
            ),
            Route(
                f"{PREFIX}/agents/{{agent_id}}/config", self._post(self.config), methods=["POST"]
            ),
            Route(
                f"{PREFIX}/agents/{{agent_id}}/rollback",
                self._post(self.rollback),
                methods=["POST"],
            ),
            Route(
                f"{PREFIX}/incidents/declare-root",
                self._post(self.declare_root),
                methods=["POST"],
            ),
            Route(
                f"{PREFIX}/incidents/{{incident_id}}/preview",
                self._get(self.preview),
                methods=["GET"],
            ),
            Route(f"{PREFIX}/jobs/{{job_id}}", self._get(self.job), methods=["GET"]),
            Route(
                f"{PREFIX}/incidents/{{incident_id}}/receipt",
                self._get(self.receipt),
                methods=["GET"],
            ),
            Route(
                f"{PREFIX}/incidents/{{incident_id}}/bundle",
                self._get(self.bundle),
                methods=["GET"],
            ),
            Route(
                f"{PREFIX}/incidents/{{incident_id}}/approve",
                self._post(self.approve),
                methods=["POST"],
            ),
            Route(
                f"{PREFIX}/incidents/{{incident_id}}/execute",
                self._post(self.execute),
                methods=["POST"],
            ),
            Route(
                f"{PREFIX}/tools/{{name:path}}/classify",
                self._post(self.classify),
                methods=["POST"],
            ),
            Route(f"{PREFIX}/upstreams", self._post(self.add_upstream), methods=["POST"]),
            Route(
                f"{PREFIX}/upstreams/{{name}}/refresh", self._post(self.refresh), methods=["POST"]
            ),
        ]
        # Quarantine, freeze, release, holds, halt and fences (W07, rippleback/contain/control.py).
        routes += ContainmentControl(core.containment).routes(PREFIX, self._get, self._post)
        # The real-stack routes of the ops tools (rippleback/gateway/control_ops.py).
        self.ops = OpsRoutes(core, LedgerIndex(core.ledger, floor=lambda: self.ops.floor))
        self.ops.is_repairing = self._repairing
        routes += self.ops.routes(PREFIX, self._get, self._post)
        self._app = Starlette(routes=routes)

    @property
    def incident_reads(self) -> IncidentReads | None:
        return self.ops.incident_reads

    @incident_reads.setter
    def incident_reads(self, reads: IncidentReads | None) -> None:
        self.ops.incident_reads = reads

    def _repairing(self) -> bool:
        jobs = self.repair.jobs.values() if self.repair is not None else ()
        return any(job.status in ("queued", "running") for job in jobs)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        if self._token is None:
            await send_json(
                send, 503, {"error": "not_configured", "message": "RB_CONTROL_TOKEN is not set"}
            )
            return
        presented = (bearer(scope) or "").encode("utf-8")
        if not hmac.compare_digest(presented, self._token):
            await self.core.record_bypass(
                source=await self._sources.source(scope),
                target="gateway-control",
                protocol="http",
                outcome="denied",
                detail=f"{'wrong' if presented else 'missing'} control credential for "
                f"{scope.get('method')} {str(scope.get('path'))[:120]}",
            )
            await send_json(
                send, 401, {"error": "unauthorized", "message": "control credential required"}
            )
            return
        await self._app(scope, receive, send)

    # ----- plumbing ----------------------------------------------------------------------------

    def _get(
        self, handler: Callable[[Request], Awaitable[Outcome]]
    ) -> Callable[[Request], Awaitable[JSONResponse]]:
        async def endpoint(request: Request) -> JSONResponse:
            try:
                status, body = await handler(request)
            except (BadRequest, ValueError) as exc:
                status, body = _fail(400, "invalid_input", str(exc))
            return JSONResponse(body, status)

        return endpoint

    def _post(
        self, handler: Callable[[Request, dict[str, Any]], Awaitable[Outcome]]
    ) -> Callable[[Request], Awaitable[JSONResponse]]:
        async def endpoint(request: Request) -> JSONResponse:
            try:
                body = await read_json(request.receive)
                key = body.get("idempotency_key")
                done = (request.url.path, key) if isinstance(key, str) else None
                if done is not None and done in self._done:
                    status, payload = self._done[done]
                else:
                    status, payload = await handler(request, body)
                    if done is not None and status < 400:
                        self._done[done] = (status, payload)
                        if len(self._done) > 2048:
                            self._done.popitem(last=False)
            except (BadRequest, ValueError) as exc:
                status, payload = _fail(400, "invalid_input", str(exc))
            logger.info("control action", extra={"path": request.url.path, "status": status})
            return JSONResponse(payload, status)

        return endpoint

    def _known(self, request: Request) -> str | None:
        agent_id = request.path_params["agent_id"]
        return agent_id if agent_id in self.core.agents else None

    # ----- read --------------------------------------------------------------------------------

    async def health(self, request: Request) -> Outcome:
        return 200, self.core.health()

    async def agents(self, request: Request) -> Outcome:
        items = []
        for agent_id in sorted(self.core.agents):
            info = self.core.agents[agent_id]
            items.append(
                {
                    "agent_id": agent_id,
                    "ref": f"agent:{agent_id}",
                    "role": info.role,
                    "state": self.core.agent_state(agent_id),
                    "fenced_by": self.core.containment.covering(agent_id),
                    "in_flight_tasks": len(self.core.tasks.open_for(agent_id)),
                    "last_action_seq": info.last_action_seq,
                    "config_version": info.config_version,
                }
            )
        return 200, {"agents": items}

    async def events(self, request: Request) -> Outcome:
        q = request.query_params
        kinds = frozenset(k for k in (q.get("kind") or "").split(",") if k)
        since_seq = int(q["since_seq"]) if q.get("since_seq") else None
        since = action_log.parse_time(q["since"]) if q.get("since") else None
        until = action_log.parse_time(q["until"]) if q.get("until") else None
        return 200, action_log.query(
            self.core.ledger,
            agent_id=q.get("agent_id"),
            task_id=q.get("task_id"),
            kinds=kinds,
            since_seq=since_seq,
            since=since,
            until=until,
            cursor=q.get("cursor"),
            limit=int(q.get("limit") or 20),
        )

    async def tools(self, request: Request) -> Outcome:
        return 200, {"tools": [entry.describe() for entry in self.core.registry.entries()]}

    async def sealed_status(self, request: Request) -> Outcome:
        task = self.core.intake.get(request.path_params["task_id"])
        if task is None:
            return _fail(404, "not_found", "no sealed task with that id")
        return 200, task.describe()

    # ----- act ---------------------------------------------------------------------------------

    async def issue_token(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = _ident(body, "agent_id", required=True)
        role = _ident(body, "role", required=True)
        assert agent_id is not None and role is not None
        implicit = body.get("implicit", False)
        if not isinstance(implicit, bool):
            raise BadRequest("implicit must be true or false")
        issued = self.core.issue_agent_token(agent_id, role, _ttl(body), implicit=implicit)
        return 201, {
            "agent_id": agent_id,
            "role": role,
            "token": issued.token,
            "expires_at": issued.identity.expires_at,
            "implicit": implicit,
        }

    async def start_task(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = request.path_params["agent_id"]
        if not IDENTIFIER.match(agent_id):
            raise BadRequest("agent_id is not valid")
        info = self.core.agents.get(agent_id)
        role = _ident(body, "role") or (info.role if info else None)
        if role is None:
            raise BadRequest("role is required for an agent the gateway has not seen")
        epoch = body.get("epoch", 0)
        if not isinstance(epoch, int) or epoch < 0:
            raise BadRequest("epoch must be a non-negative integer")
        try:
            grant = await self.core.start_task(
                agent_id,
                role,
                parent_message=_match(body, "parent_message", MESSAGE_REF),
                redo_of=_match(body, "redo_of", TASK_REF),
                spec_hash=_match(body, "spec_hash", SHA256),
                context_id=_ident(body, "context_id"),
                config_version=_ident(body, "config_version"),
                epoch=epoch,
                ttl_seconds=_ttl(body),
            )
        except TaskRefused as exc:
            return exc.http_status, exc.payload()
        assert grant is not None
        return 201, {
            "task_id": grant.task_id,
            "task": f"task:{grant.task_id}",
            "token": grant.token,
            "expires_at": grant.expires_at,
            "context_id": grant.context_id,
            "config_version": grant.config_version,
            "epoch": grant.epoch,
        }

    async def submit(self, request: Request, body: dict[str, Any]) -> Outcome:
        prompt, sealed = body.get("prompt"), body.get("sealed", True)
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
            raise BadRequest("prompt must be non-empty text of at most 64 KiB")
        if not isinstance(sealed, bool):
            raise BadRequest("sealed must be true or false")
        key = body.get("idempotency_key")
        task = self.core.submit_sealed_task(
            prompt, sealed=sealed, idempotency_key=key if isinstance(key, str) else None
        )
        return 202, {**task.describe(), "status": task.status}

    async def config(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = self._known(request)
        if agent_id is None:
            return _fail(
                404, "not_found", "no agent with that id; GET /control/v1/agents lists them"
            )
        prompt, tools, model_id = body.get("prompt"), body.get("tools"), body.get("model_id")
        temperature, changed_by = body.get("temperature"), body.get("changed_by", "control-api")
        if prompt is None and tools is None and model_id is None:
            raise BadRequest("give at least one of prompt, tools, model_id")
        if prompt is not None and (not isinstance(prompt, str) or len(prompt) > MAX_PROMPT):
            raise BadRequest("prompt must be text of at most 64 KiB")
        if tools is not None and not (
            isinstance(tools, list) and all(isinstance(t, str) for t in tools)
        ):
            raise BadRequest("tools must be a list of tool names")
        if temperature is not None and not isinstance(temperature, int | float):
            raise BadRequest("temperature must be a number")
        change = await self.core.change_config(
            agent_id,
            prompt=prompt,
            tools=tools,
            model_id=model_id if isinstance(model_id, str) else None,
            temperature=float(temperature) if temperature is not None else None,
            changed_by=str(changed_by)[:128],
        )
        changed = [n for n, v in (("prompt", prompt), ("tools", tools), ("model", model_id)) if v]
        if self.core.review is not None and isinstance(prompt, str) and prompt:
            self.core.review.intake(
                "config", f"config:{change.config_version}", f"new prompt of {agent_id}:\n{prompt}"
            )
        await self.ops.raise_control_alert(
            "monitor.config_change",
            f"the configuration of {agent_id} changed ({', '.join(changed)}) by {changed_by}",
        )
        return 201, {
            "config_version": f"config:{change.config_version}",
            "agent_id": agent_id,
            "prompt_hash": change.prompt_hash,
            "tools_hash": change.tools_hash,
            "model_id": change.model_id,
        }

    async def approve(self, request: Request, body: dict[str, Any]) -> Outcome:
        incident_id = request.path_params["incident_id"]
        if self.repair is not None and incident_id in self.repair.incidents:
            return await self.repair.approve(incident_id, body)
        return await control_incidents.approve(self.core, incident_id, body)

    # ----- repair (W08/W09): the service is attached by the process that owns the stack ------
    async def preview(self, request: Request) -> Outcome:
        incident_id = request.path_params["incident_id"]
        if self.repair is None or incident_id not in self.repair.incidents:
            return _fail(404, "not_found", f"no incident {incident_id}")
        return 200, self.repair.preview(incident_id)

    async def execute(self, request: Request, body: dict[str, Any]) -> Outcome:
        incident_id = request.path_params["incident_id"]
        if self.repair is None:
            return await self.not_yet("W08")(request, body)
        if incident_id not in self.repair.incidents:
            return _fail(404, "not_found", f"no incident {incident_id}")
        key = body.get("idempotency_key")
        job = await self.repair.execute(
            incident_id,
            idempotency_key=key if isinstance(key, str) else None,
            cancel_root_tasks=body.get("cancel_root_tasks") is True,
        )
        return 202, {"job_id": f"job:{job.job_id}", "status": "accepted"}

    async def rollback(self, request: Request, body: dict[str, Any]) -> Outcome:
        agent_id = request.path_params["agent_id"]
        if self.repair is None:
            return await self.not_yet("W08")(request, body)
        if agent_id not in self.core.agents:
            return _fail(404, "not_found", f"no agent {agent_id}")
        mode = body.get("mode", "sound")
        if mode not in ("sound", "agent_only", "snapshot"):
            raise BadRequest("mode is sound, agent_only or snapshot")
        key = body.get("idempotency_key")
        job = await self.repair.rollback_agent(
            agent_id, mode=mode, idempotency_key=key if isinstance(key, str) else None
        )
        return 202, {"job_id": f"job:{job.job_id}", "status": "accepted"}

    async def declare_root(self, request: Request, body: dict[str, Any]) -> Outcome:
        """Contain and repair from a root the operator names (a task, a record, a document)."""
        if self.repair is None:
            return await self.not_yet("W08")(request, body)
        root = body.get("root")
        if not isinstance(root, str) or not root.strip() or len(root) > 300:
            raise BadRequest("root must be text of at most 300 characters")
        key = body.get("idempotency_key")
        try:
            job = await self.repair.declare_root(
                root, idempotency_key=key if isinstance(key, str) else None
            )
        except LookupError as error:
            return _fail(404, "not_found", str(error))
        return 202, {"job_id": f"job:{job.job_id}", "status": "accepted"}

    async def receipt(self, request: Request) -> Outcome:
        """The signed receipt of a repaired incident (JSON)."""
        incident_id = request.path_params["incident_id"]
        if self.repair is None or incident_id not in self.repair.incidents:
            return _fail(404, "not_found", f"no incident {incident_id}")
        bundle = self.repair.bundles.get(incident_id)
        if bundle is None:
            return _fail(404, "not_found", f"incident {incident_id} has no receipt yet")
        return 200, dict(bundle.receipt)

    async def bundle(self, request: Request) -> Outcome:
        """The export bundle (ZIP, base64) with the keys a verifier pins."""
        incident_id = request.path_params["incident_id"]
        if self.repair is None or incident_id not in self.repair.incidents:
            return _fail(404, "not_found", f"no incident {incident_id}")
        if incident_id not in self.repair.bundles:
            return _fail(404, "not_found", f"incident {incident_id} has no receipt yet")
        return 200, self.repair.export(incident_id)

    async def job(self, request: Request) -> Outcome:
        if self.repair is None:
            return self.not_unavailable()
        try:
            return 200, self.repair.job(request.path_params["job_id"]).describe()
        except KeyError:
            return _fail(404, "not_found", "no such job")

    @staticmethod
    def not_unavailable() -> Outcome:
        return 501, {"error": "not_implemented", "message": "no repair service is attached"}

    def not_yet(self, owner: str) -> Callable[[Request, dict[str, Any]], Awaitable[Outcome]]:
        async def handler(request: Request, body: dict[str, Any]) -> Outcome:
            message = (
                f"{request.url.path} arrives with {owner}; the request shape is in CONTROL_API.md"
            )
            return 501, {"error": "not_implemented", "message": message, "owner": owner}

        return handler

    async def classify(self, request: Request, body: dict[str, Any]) -> Outcome:
        name = request.path_params["name"]
        try:
            effect_class = EffectClass(str(body.get("effect_class")))
            risk = Risk(
                body.get("risk", "high" if effect_class is EffectClass.IRREVERSIBLE else "low")
            )
        except ValueError as exc:
            raise BadRequest(f"effect_class or risk is not valid: {exc}") from exc
        read_only = body.get("read_only", effect_class is EffectClass.NONE)
        # Registration declares whether the tool keeps state across calls; an operator who does
        # not say is taken to mean it does, the conservative reading (tools.md section 2).
        stateful = body.get("stateful", True)
        if not isinstance(read_only, bool) or not isinstance(stateful, bool):
            raise BadRequest("read_only and stateful must be true or false")
        tool_class = ToolClass(effect_class, read_only, risk, stateful=stateful)
        try:
            entry = self.core.registry.classify(name, tool_class)
        except KeyError:
            return _fail(404, "not_found", f"no tool named {name}")
        logger.info("tool classified", extra=entry.describe())
        return 200, entry.describe()

    async def add_upstream(self, request: Request, body: dict[str, Any]) -> Outcome:
        name = _ident(body, "name", required=True)
        url, trusted, mode = body.get("url"), body.get("trusted", False), body.get("mode", "auto")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise BadRequest("url must be an http(s) URL")
        if not isinstance(trusted, bool) or mode not in ("auto", "legacy", "2026-07-28"):
            raise BadRequest("trusted must be a boolean; mode is auto, legacy or 2026-07-28")
        assert name is not None
        config = UpstreamConfig(name=name, url=url, trusted=trusted, mode=mode)
        try:
            tools = await self.core.upstreams.add(config, self.core.registry)
        except ValueError as exc:
            return _fail(409, "conflict", str(exc))
        except UpstreamError as exc:
            return _fail(502, "upstream_unavailable", str(exc))
        return 201, {"name": name, "trusted": trusted, "tools": tools}

    async def refresh(self, request: Request, body: dict[str, Any]) -> Outcome:
        name = request.path_params["name"]
        if name not in self.core.upstreams.names():
            return _fail(404, "not_found", f"no tool server named {name}")
        try:
            tools = await self.core.upstreams.refresh(name, self.core.registry)
        except UpstreamError as exc:
            return _fail(502, "upstream_unavailable", str(exc))
        return 200, {"name": name, "tools": tools}
