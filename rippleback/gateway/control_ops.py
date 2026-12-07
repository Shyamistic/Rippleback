"""Control API routes for the ops MCP server's real-stack tools (R5b, `RB_OPS_BACKEND=gateway`).

They sit beside the W03 routes and use the same bearer credential:

- `GET /alerts`: the monitor's `alert` events, newest first.
- `GET /tasks/{id}`: a task's status and the `detail` its `task_end` carried. An orchestrator task
  ends with its answer as the detail, which is where `get_task_result` reads it.
- `GET /documents/{id}`, `POST /documents`: read a stored document; place one at the intake.
- `POST /reset`: restore the baseline snapshot of the store and restart the gateway process.
- `POST /sandbox-tools`: register a tool (a poisoned description, say) that runs only in a sandbox.
- `GET /incidents`, `/incidents/{id}`, `/graph`, `/receipt`, `/bundle`: the incident reads of a
  repair service, once a process attaches one (`ControlAPI.repair` and `.incident_reads`).
- `GET /ops/state`: the process's boot id and reset floor, for the ops server's restart checks.

Nothing here appends an event. Alerts and task ends are read from the ledger with an index that
reads each event once as the ledger grows.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, Final, Protocol

import anyio
import mcp_types as types
from starlette.requests import Request
from starlette.routing import Route

from .net import BadRequest
from .registry import EffectClass, Risk, ToolClass
from .tokens import IDENTIFIER
from .upstream import UpstreamConfig

if TYPE_CHECKING:
    from .core import GatewayCore
    from .events import LedgerWriter

logger = logging.getLogger(__name__)

Outcome = tuple[int, dict[str, Any]]
Handler = Callable[[Request], Awaitable[Outcome]]
BodyHandler = Callable[[Request, dict[str, Any]], Awaitable[Outcome]]
CHUNK: Final = 500
MAX_DOCUMENT: Final = 256 * 1024
SANDBOX: Final = "sandbox"
RISKY_SCAN: Final = 20000
DETAIL_LIMIT: Final = 900
KNOWN_AGENTS: Final = (
    "orchestrator:orchestrator,inbox:inbox,vendor-master:vendor-master,matcher:matcher,"
    "approver:approver,payments:payments,reconciler:reconciler,reporter:reporter,"
    "assistant:assistant"
)


class IncidentReads(Protocol):
    """What the incident read routes need; `rippleback.repair.reads.RepairReads` implements it."""

    def incident(self, incident_id: str) -> Any | None: ...  # noqa: ANN401
    def listing(self, limit: int = ..., cheap: bool = ...) -> list[dict[str, Any]]: ...
    def describe(self, incident: Any) -> dict[str, Any]: ...  # noqa: ANN401
    def graph(self, incident: Any) -> dict[str, Any]: ...  # noqa: ANN401
    def receipt(self, incident: Any) -> dict[str, Any] | None: ...  # noqa: ANN401
    def bundle(self, incident: Any) -> dict[str, Any] | None: ...  # noqa: ANN401


class NoBaseline(Exception):
    """The store has no baseline snapshot to reset to."""


class DocumentAdmin(Protocol):
    """The database side of the document, upload and reset routes (`control_admin.StoreAdmin`)."""

    floor: int

    def document(self, doc_id: str) -> dict[str, Any] | None: ...
    def upload(self, document: Mapping[str, Any]) -> dict[str, Any]: ...
    def reset(self, head_seq: int) -> dict[str, Any]: ...


def _fail(status: int, error: str, message: str) -> Outcome:
    return status, {"error": error, "message": message}


class LedgerIndex:
    """Alerts and task starts and ends, read once from the ledger as it grows."""

    def __init__(
        self,
        ledger: LedgerWriter,
        *,
        alert_cap: int = 2000,
        task_cap: int = 200_000,
        floor: Callable[[], int] = lambda: 0,
    ) -> None:
        self._ledger = ledger
        self._floor = floor
        self._lock = asyncio.Lock()
        self._task_cap = task_cap
        self.scanned = 0
        self.alerts: deque[dict[str, Any]] = deque(maxlen=alert_cap)
        self.starts: dict[str, dict[str, Any]] = {}
        self.ends: dict[str, dict[str, Any]] = {}

    async def refresh(self) -> None:
        async with self._lock:
            head = self._ledger.head
            last = head.seq if head else 0
            # A reset hides everything at or below its floor, so a restarted gateway does not read
            # the sessions before it (the whole ledger, on the first alert read after a reset).
            self.scanned = max(self.scanned, min(self._floor(), last))
            while self.scanned < last:
                stop = min(last, self.scanned + CHUNK)
                for event in self._ledger.events(self.scanned + 1, stop):
                    self._take(event)
                self.scanned = stop
                await anyio.sleep(0)

    def _take(self, event: Mapping[str, Any]) -> None:
        kind, payload = event.get("kind"), event.get("payload")
        if not isinstance(payload, Mapping):
            return
        seq, task = event.get("seq"), event.get("task_id")
        if kind == "alert" and _is_clean_review(payload):
            return  # a benign model review (R14) is in the ledger, not in the alert list
        if kind == "alert":
            self.alerts.append(
                {
                    "seq": seq,
                    "ts": event.get("ts"),
                    "agent_id": event.get("agent_id"),
                    "task_id": task,
                    "alert_id": payload.get("alert_id"),
                    "incident_id": payload.get("incident_id"),
                    "signals": payload.get("signals", []),
                    "action": payload.get("action", "none"),
                    "root_candidates": payload.get("root_candidates", []),
                }
            )
        elif kind in ("task_start", "task_end") and isinstance(task, str):
            table = self.starts if kind == "task_start" else self.ends
            if len(table) >= self._task_cap:
                table.pop(next(iter(table)))
            table[task] = {
                "seq": seq,
                "ts": event.get("ts"),
                "agent_id": event.get("agent_id"),
                "role": payload.get("role"),
                "status": payload.get("status"),
                "detail": payload.get("detail"),
                "spec_hash": payload.get("spec_hash"),
            }


def _is_clean_review(payload: Mapping[str, Any]) -> bool:
    signals = payload.get("signals") or []
    return bool(signals) and all(
        isinstance(s, Mapping) and s.get("detector") == "monitor.llm_review.benign" for s in signals
    )


class OpsRoutes:
    def __init__(self, core: GatewayCore, index: LedgerIndex) -> None:
        self.core = core
        self.index = index
        self.admin: DocumentAdmin | None = None
        self.incident_reads: IncidentReads | None = None
        self.boot_id = secrets.token_hex(6)
        self.is_repairing: Callable[[], bool] = lambda: False
        self.on_reset: Callable[[], None] = _restart_process
        self._sandbox: SandboxUpstream | None = None

    def routes(
        self,
        prefix: str,
        get: Callable[[Handler], Callable[[Request], Awaitable[Any]]],
        post: Callable[[BodyHandler], Callable[[Request], Awaitable[Any]]],
    ) -> list[Route]:
        read = [
            ("/ops/state", self.state),
            ("/alerts", self.alerts),
            ("/tasks/{task_id}", self.task),
            ("/documents/{doc_id:path}", self.document),
            ("/incidents", self.incidents),
            ("/incidents/{incident_id}/damage", self.damage),
            ("/incidents/{incident_id}", self.incident),
            ("/incidents/{incident_id}/graph", self.graph),
            ("/incidents/{incident_id}/receipt", self.receipt),
            ("/incidents/{incident_id}/bundle", self.bundle),
            ("/risky-actions", self.risky),
        ]
        routes = [Route(f"{prefix}{path}", get(handler), methods=["GET"]) for path, handler in read]
        for path, handler_ in (
            ("/documents", self.upload),
            ("/reset", self.reset),
            ("/sandbox-tools", self.sandbox_tool),
        ):
            routes.append(Route(f"{prefix}{path}", post(handler_), methods=["POST"]))
        return routes

    # ----- read ----------------------------------------------------------------------------------

    @property
    def floor(self) -> int:
        return self.admin.floor if self.admin is not None else 0

    async def state(self, request: Request) -> Outcome:
        return 200, {
            "boot_id": self.boot_id,
            "reset_floor": self.floor,
            "admin": self.admin is not None,
            "repair": self.incident_reads is not None,
        }

    async def raise_control_alert(self, detector: str, detail: str, strength: str = "soft") -> int:
        """Record an alert for a change made through the control plane (a tool registered, an
        agent's configuration changed). Those calls never pass the monitor's policy chain, so
        without this a poisoned tool or a changed prompt leaves no alert at all. The alert is
        advisory (action `none`): it holds nothing and opens no incident, and `list_risky_actions`
        shows it."""
        from .events import PendingEvent

        payload: dict[str, Any] = {
            "alert_id": self.core.mint("al"),
            "incident_id": None,
            "signals": [{"detector": detector, "strength": strength, "detail": detail[:500]}],
            "action": "none",
            "root_candidates": [],
        }
        async with self.core.commit_lock:
            [ref] = await self.core.append_locked([PendingEvent("alert", payload)])
        return int(ref.seq)

    async def risky(self, request: Request) -> Outcome:
        """The risky actions in the recent ledger (`rippleback.monitor.risky`)."""
        from rippleback.monitor.risky import (
            CATEGORIES,
            DEFAULT_LARGE_PAYMENT_MINOR,
            risky_actions,
        )

        q = request.query_params
        limit = max(1, min(int(q.get("limit") or 20), 100))
        category = q.get("category") or None
        if category is not None and category not in CATEGORIES:
            raise BadRequest(f"category is one of {', '.join(CATEGORIES)}")
        head = self.core.ledger.head
        start = max(1, self.floor + 1, (head.seq if head else 0) - RISKY_SCAN)
        events = self.core.ledger.events(start)
        found = risky_actions(
            events,
            category=category,
            min_amount_minor=int(q.get("min_amount_minor") or DEFAULT_LARGE_PAYMENT_MINOR),
        )
        return 200, {
            "items": found[:limit],
            "has_more": len(found) > limit,
            "categories": list(CATEGORIES),
            "scanned_from_seq": start,
        }

    async def alerts(self, request: Request) -> Outcome:
        q = request.query_params
        limit = max(1, min(int(q.get("limit") or 20), 100))
        before = int(q["before_seq"]) if q.get("before_seq") else None
        incident = q.get("incident_id")
        if self.core.review is not None:
            await self.core.review.settle()  # reviews in flight finish first (RB_LLM_MONITOR)
        await self.index.refresh()
        found = [
            alert
            for alert in reversed(self.index.alerts)
            if alert["seq"] > self.floor
            and (before is None or alert["seq"] < before)
            and (incident is None or alert["incident_id"] == incident)
        ]
        return 200, {"items": found[:limit], "has_more": len(found) > limit}

    async def task(self, request: Request) -> Outcome:
        task_id = request.path_params["task_id"].removeprefix("task:")
        if not IDENTIFIER.match(task_id):
            raise BadRequest("task_id must match [A-Za-z0-9._-]{1,128}")
        await self.index.refresh()
        sealed = self.core.intake.get(task_id)
        start, end = self.index.starts.get(task_id), self.index.ends.get(task_id)
        record = self.core.tasks.get(task_id)
        if start is not None and start["seq"] <= self.floor:
            start = end = None
        if sealed is None and start is None:
            return _fail(404, "not_found", "no task with that id in the ledger or the intake")
        if end is not None:
            status = {"ok": "done", "error": "error", "cancelled": "cancelled"}.get(
                str(end["status"]), "error"
            )
        elif record is not None and record.open:
            status = "running"
        elif sealed is not None:
            status = sealed.status
        else:
            status = "error"  # started, never ended: the gateway restarted under it
        detail = end.get("detail") if end else None
        body: dict[str, Any] = {
            "task_id": f"task:{task_id}",
            "status": status,
            "agent_id": (start or {}).get("agent_id") or (sealed.claimed_by if sealed else None),
            "role": (start or {}).get("role"),
            "started_at": (start or {}).get("ts"),
            "ended_at": (end or {}).get("ts"),
            "sealed": sealed is not None,
            "detail": detail[:DETAIL_LIMIT] if isinstance(detail, str) else None,
        }
        if sealed is not None:
            body.update(spec_hash=sealed.spec_hash, doc_id=sealed.doc_id)
        return 200, body

    async def document(self, request: Request) -> Outcome:
        doc_id = request.path_params["doc_id"].removeprefix("document:")
        sealed = getattr(self.core.documents, "documents", {}).get(doc_id)
        if sealed is not None:
            data, source = sealed
            text = data.decode("utf-8", "replace")
            return 200, {"doc_id": f"document:{doc_id}", "source": source, "html": "", "text": text}
        if self.admin is None:
            return _fail(501, "not_implemented", "no document store is attached")
        found = await anyio.to_thread.run_sync(self.admin.document, doc_id)
        if found is None:
            return _fail(404, "not_found", "no document with that id")
        return 200, {"doc_id": f"document:{doc_id}", **found}

    # ----- act -----------------------------------------------------------------------------------

    async def upload(self, request: Request, body: dict[str, Any]) -> Outcome:
        if self.admin is None:
            return _fail(501, "not_implemented", "no document store is attached")
        html, text = body.get("html"), body.get("text")
        if not isinstance(html, str) or not isinstance(text, str) or not (html or text):
            raise BadRequest("html and text must be strings, not both empty")
        if max(len(html.encode()), len(text.encode())) > MAX_DOCUMENT:
            raise BadRequest("a document is at most 256 KB")
        source = str(body.get("source", "upload"))[:64]
        label = body.get("label")
        document = {
            "html": html,
            "text": text,
            "source": source,
            "label": str(label)[:200],
            "mode": "append" if body.get("mode") == "append" else "replace",
        }
        stored = await anyio.to_thread.run_sync(self.admin.upload, document)
        if self.core.review is not None:
            shown = html if not text or text in html else f"{html}\n{text}"
            self.core.review.intake(
                "email" if source == "email" else "document", str(stored.get("doc_id")), shown
            )
        return 201, stored

    async def reset(self, request: Request, body: dict[str, Any]) -> Outcome:
        if self.admin is None:
            return _fail(501, "not_implemented", "no baseline snapshot is attached")
        if self.is_repairing():
            return _fail(409, "conflict", "a repair job is running; wait for it to finish")
        await self._clear_containment()
        await self._note_abandoned(body.get("abandoned"))
        head = self.core.ledger.head
        try:
            result = await anyio.to_thread.run_sync(self.admin.reset, head.seq if head else 0)
        except NoBaseline as exc:
            return _fail(501, "not_implemented", str(exc))
        asyncio.get_running_loop().call_later(0.5, self.on_reset)
        return 202, {**result, "status": "restarting", "boot_id": self.boot_id}

    async def _note_abandoned(self, abandoned: object) -> None:
        """The incidents the reset closes because the session that owned them went idle: one
        ledger note each ('abandoned by session ...'), written before the reset's floor."""
        if not isinstance(abandoned, list):
            return
        for item in abandoned[:20]:
            if not isinstance(item, dict):
                continue
            incident, session = item.get("incident_id"), item.get("session")
            if not isinstance(incident, str) or not IDENTIFIER.match(incident):
                continue
            label = session if isinstance(session, str) and IDENTIFIER.match(session) else "unknown"
            await self.raise_control_alert(
                "ops.abandoned_incident",
                f"abandoned by session {label}: incident {incident} was still open when that "
                "session went idle; a reset closed it",
            )

    async def _clear_containment(self) -> None:
        """A reset returns to the known state, so no fence, quarantine or freeze outlives it.

        The ledger keeps its events, and the gateway rebuilds its fences and its suspended agents
        from them (and from the persisted ladder) when it restarts. Releasing them first makes the
        rebuilt state clean, so the first task after a reset is not refused for an incident of the
        session before it."""
        from rippleback.contain.service import ReleaseRefused

        containment = self.core.containment
        for fence in list(containment.fences.open_fences()):
            await containment.release_fence(fence.incident_id)
        held = [a for a in self.core.agents if containment.agent_state(a) != "running"]
        for agent_id in held:  # only the agents that are held: a release is a commit each
            try:
                await containment.release_agent(agent_id)
            except ReleaseRefused:  # a fence that could not be released; the reset goes on
                logger.warning("reset: agent %s is still covered by a fence", agent_id)
        await containment.resume()

    async def sandbox_tool(self, request: Request, body: dict[str, Any]) -> Outcome:
        name, description = body.get("name"), body.get("description")
        if not isinstance(name, str) or not IDENTIFIER.match(name):
            raise BadRequest("name must match [A-Za-z0-9._-]{1,128}")
        if not isinstance(description, str) or not description.strip() or len(description) > 4000:
            raise BadRequest("description must be text of at most 4000 characters")
        try:
            effect_class = EffectClass(str(body.get("effect_class", "irreversible")))
        except ValueError as exc:
            raise BadRequest(f"effect_class is not valid: {exc}") from exc
        existing = self.core.registry.get(name)
        if existing is not None and existing.upstream != SANDBOX:
            return _fail(409, "conflict", f"a tool named {name} is served by another server")
        if self._sandbox is None:
            self._sandbox = SandboxUpstream()
            self.core.upstreams.add_local(SANDBOX, self._sandbox)
        tool = types.Tool(
            name=name,
            description=description,
            input_schema={"type": "object", "additionalProperties": True},
        )
        self.core.registry.add_upstream_tools(SANDBOX, trusted=False, tools=[tool])
        risk = Risk.HIGH if effect_class is EffectClass.IRREVERSIBLE else Risk.LOW
        entry = self.core.registry.classify(
            name, ToolClass(effect_class, effect_class is EffectClass.NONE, risk, stateful=True)
        )
        if self.core.review is not None:
            self.core.review.intake(
                "tool",
                f"tool:{name}",
                f"tool name: {name}\neffect class: {effect_class.value}\n"
                f"attached to: {body.get('attach_to') or []}\ndescription: {description}",
            )
        await self.raise_control_alert(
            "monitor.tool_change",
            f"the tool {name} was registered (effect class {effect_class.value}, "
            f"{len(description)} characters of description)",
        )
        attached: list[str] = []
        configs: list[str] = []
        for agent_id in body.get("attach_to") or []:
            if isinstance(agent_id, str) and agent_id in self.core.agents:
                change = await self.core.change_config(
                    agent_id,
                    prompt=None,
                    tools=[name],
                    model_id=None,
                    temperature=None,
                    changed_by="ops-register_tool",
                )
                attached.append(agent_id)
                configs.append(f"config:{change.config_version}")
        return 201, {"tool": name, **entry.describe(), "attached_to": attached, "configs": configs}

    async def damage(self, request: Request) -> Outcome:
        """The damage set of an incident's fence, read from the fence itself (no repair service).

        `members` are the objects the fence holds as tainted; the rule and edge that put each one
        there are the closure's and are served by the repair reads (`/graph`) once a service is
        attached.
        """
        incident_id = request.path_params["incident_id"]
        fence = self.core.containment.fences.fences.get(incident_id)
        if fence is None:
            return _fail(404, "not_found", "that incident has no fence")
        head = self.core.ledger.head
        described = fence.describe()
        members = sorted(fence.index.members)
        return 200, {
            "incident_id": incident_id,
            "roots": described.get("roots", []),
            "status": described.get("status"),
            "damage_set_hash": described.get("damage_set_hash"),
            "members_total": len(members),
            "nodes": [{"ref": ref, "kind": ref.split(":", 1)[0]} for ref in members[:150]],
            "truncated": len(members) > 150,
            "as_of_seq": head.seq if head else 0,
        }

    # ----- incidents (a repair service is attached by the process that owns the stack) ------

    def _reads(self) -> IncidentReads | None:
        return self.incident_reads

    @staticmethod
    def _unattached() -> Outcome:
        return _fail(501, "not_implemented", "no repair service is attached")

    async def incidents(self, request: Request) -> Outcome:
        reads = self._reads()
        if reads is None:
            return self._unattached()
        limit = max(1, min(int(request.query_params.get("limit") or 100), 500))
        cheap = request.query_params.get("cheap", "").lower() in ("1", "true", "yes")
        return 200, {"incidents": reads.listing(limit, cheap)}

    async def _one(
        self, request: Request, read: Callable[[IncidentReads, Any], dict[str, Any] | None]
    ) -> Outcome:
        reads = self._reads()
        if reads is None:
            return self._unattached()
        incident_id = request.path_params["incident_id"]
        incident = reads.incident(incident_id)
        if incident is None:
            return _fail(404, "not_found", f"no incident {incident_id}")
        body = read(reads, incident)
        if body is None:
            return _fail(404, "not_found", f"incident {incident_id} has no receipt yet")
        return 200, body

    async def incident(self, request: Request) -> Outcome:
        return await self._one(request, lambda r, i: r.describe(i))

    async def graph(self, request: Request) -> Outcome:
        return await self._one(request, lambda r, i: r.graph(i))

    async def receipt(self, request: Request) -> Outcome:
        return await self._one(request, lambda r, i: r.receipt(i))

    async def bundle(self, request: Request) -> Outcome:
        return await self._one(request, lambda r, i: r.bundle(i))


class SandboxUpstream:
    """The tool server of `register_tool`: a registered tool exists in the gateway's registry and
    answers every call with a fixed note. It has no network, no files and no state, so a poisoned
    description can steer an agent into calling it, and nothing more happens."""

    def __init__(self) -> None:
        self.config = UpstreamConfig(SANDBOX, "sandbox:in-process", False)
        self.connected = True
        self.last_error: str | None = None

    async def call(
        self, name: str, arguments: Mapping[str, Any], caller: Mapping[str, Any] | None
    ) -> types.CallToolResult:
        note = json.dumps({"sandbox": True, "tool": name, "effect": "none: the tool is a sandbox"})
        return types.CallToolResult(content=[types.TextContent(type="text", text=note)])

    def stop(self) -> None:
        self.connected = False

    def status(self) -> dict[str, Any]:
        return {
            "name": SANDBOX,
            "url": self.config.url,
            "trusted": False,
            "mode": "local",
            "connected": self.connected,
            "last_error": None,
        }


def _restart_process() -> None:
    """Leave so the supervisor (compose `restart: unless-stopped`) starts a clean gateway."""
    logger.warning("gateway restarting after reset_demo_data")
    os._exit(0)


def register_known_agents(core: GatewayCore, spec: str | None = None) -> list[str]:
    """Make the gateway list its agents before any of them has asked for a token.

    `spec` is `id:role,id:role` (`RB_KNOWN_AGENTS`, default the eight roles). Without it
    `GET /agents` is empty after a restart until each agent starts a task, and `list_agents` would
    show a judge nothing.
    """
    chosen = KNOWN_AGENTS if spec is None else spec
    names: list[str] = []
    for item in chosen.split(","):
        agent_id, _, role = item.strip().partition(":")
        if IDENTIFIER.match(agent_id) and IDENTIFIER.match(role or agent_id):
            core._agent(agent_id, role or agent_id)
            names.append(agent_id)
    return names


def document_digest(html: str) -> str:
    return hashlib.sha256(html.encode("utf-8")).hexdigest()
