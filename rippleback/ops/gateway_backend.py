"""The ops backend over the real gateway: `RB_OPS_BACKEND=gateway`, through the control API.

The ops server holds the control API's credential (`RB_CONTROL_TOKEN`, the value the gateway
holds), and the API listens on ops_net only; the judge-facing hop stays authless (addendum 1.1). At
start the adapter probes the control API and serves exactly the tools whose routes answered, so a
route that is missing, unconfigured or still `501` never reaches `tools/list` (decision OPS-03). It
probes again every few seconds and only ever adds tools, so a repair service that attaches after
the ops server started appears without a restart, and a gateway restart does not make tools vanish.
Every upstream call has a deadline, and anything but a clean answer becomes a plain error. A 401
from the gateway means the ops credential is wrong: the judge sees `backend_restarting`, never a
permission error, and the ops log says which credential to fix.

Routes used (rippleback/gateway/CONTROL_API.md): `GET /control/v1/health|agents|events|alerts|
tasks/{id}|documents/{id}|incidents...|ops/state`, `POST /control/v1/agents/{id}/quarantine|
release|config|rollback`, `/incidents/{id}/approve|execute`, `/sealed-tasks`, `/documents`,
`/sandbox-tools` and `/reset`. The repair tools are `repair_tools.RepairTools`, shared with the
simulation backend.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Final

import anyio
import httpx2

from .backend import (
    ActionLogQuery,
    AgentConfigChange,
    DocumentUpload,
    FaultInjection,
    InboundEmail,
    OpsBackend,
    StoredDocument,
    SubmittedTask,
    ToolRegistration,
)
from .config import OpsConfig
from .envelope import ErrorCode, JsonObject, OpsError, backend_restarting, invalid_input, not_found
from .fault_delivery import hidden_html, list_library, plan_fault
from .jobs import JobWork, ProgressFn
from .neutralize import scan_document
from .pagination import SeqPage, Window
from .repair_tools import RepairTools

logger = logging.getLogger("rippleback.ops.gateway")

CONTROL: Final = "/control/v1"
WITNESS_ABSENT: Final = (
    "not deployed on this host (see docs/WITNESS.md); a receipt's checkpoint is signed by this "
    "gateway's repair service, not by an independent witness"
)
PROBE_ID: Final = "ops-probe-0"
AGENT_HINT: Final = "Call list_agents for the current agent ids."
EVENT_KINDS: Final[dict[str, str]] = {
    "task_start": "task_start",
    "task_end": "task_end",
    "read": "read",
    "query": "predicate_read",
    "write": "write",
    "queue": "read",
    "message": "msg_send,msg_deliver",
    "spawn": "spawn",
    "effect": "effect_submit,effect_release,effect_compensate",
    "alert": "alert",
}
_UNSAFE: Final = re.compile(r"[^A-Za-z0-9 ._:@#()>/,=+-]")
_REF: Final = re.compile(r"^[a-z_]+:[A-Za-z0-9._-]{1,128}$")
_IDENT: Final = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SCAN_PAGES: Final = 10
REPROBE_S: Final = 10.0
TASK_POLL_S: Final = 0.5
UNTAKEN_AFTER_S: Final = 60.0
RESTART_WAIT_S: Final = 120.0

#: Every tool this adapter serves when each control-API route it needs answers. The server lists
#: the subset the probe finds (docs/TOOLS.md is generated from this set).
CAPABILITIES: Final = frozenset(
    {
        "list_agents",
        "get_agent",
        "get_action_log",
        "get_alerts",
        "list_risky_actions",
        "get_system_health",
        "list_incidents",
        "get_incident",
        "get_damage_graph",
        "get_receipt",
        "verify_receipt",
        "compare_repair_strategies",
        "get_boundary_events",
        "get_document",
        "get_task_status",
        "get_task_result",
        "list_fault_library",
        "quarantine_agent",
        "release_agent",
        "rollback_agent",
        "approve_repair",
        "execute_repair",
        "submit_task",
        "reset_demo_data",
        "upload_document",
        "send_inbound_email",
        "set_agent_config",
        "register_tool",
        "inject_fault",
    }
)


def _clean(text: object) -> str:
    """Gateway summaries are templates over identifiers; drop anything else before relaying."""
    return _UNSAFE.sub("", str(text))[:200]


def _refs(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [value for value in values if isinstance(value, str) and _REF.match(value)]


def _objects(body: Mapping[str, Any], key: str) -> list[JsonObject]:
    values = body.get(key, [])
    return (
        [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []
    )


class Upstream:
    """JSON over HTTP with a deadline; transport faults and 5xx become `backend_restarting`."""

    def __init__(self, client: httpx2.AsyncClient, timeout_s: float, name: str) -> None:
        self._client = client
        self._timeout = timeout_s
        self._name = name

    async def call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: object = None,
    ) -> tuple[int, JsonObject]:
        """A read is tried twice: a gateway that answered 5xx or dropped one connection (a
        restart, a busy moment on a small host) usually answers the second time."""
        try:
            return await self._once(method, path, params=params, body=body)
        except OpsError:
            if method != "GET":
                raise
            await anyio.sleep(0.5)
            return await self._once(method, path, params=params, body=body)

    async def _once(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: object = None,
    ) -> tuple[int, JsonObject]:
        try:
            with anyio.fail_after(self._timeout):
                response = await self._client.request(method, path, params=params, json=body)
        except (TimeoutError, httpx2.HTTPError):
            raise backend_restarting() from None
        if response.status_code == 401:
            logger.error("the %s refused the ops service credential", self._name)
            raise backend_restarting()
        if response.status_code >= 500 and response.status_code != 501:
            raise backend_restarting()
        try:
            decoded = response.json()
        except ValueError:
            decoded = None
        if isinstance(decoded, dict):
            return response.status_code, decoded
        if response.status_code in (404, 501):
            return response.status_code, {}
        raise backend_restarting()


class GatewayBackend(RepairTools, OpsBackend):
    label = "gateway"
    detail = (
        "the real Rippleback gateway: control API over PostgreSQL, the real monitor, agent "
        "containers and the repair service"
    )
    real_stack = True
    real_note = (
        "THIS ENDPOINT RUNS ON THE REAL STACK: the gateway, store, monitor and agent containers "
        "of Rippleback, with a mock bank and mock mail. compare_repair_strategies is not "
        "built yet."
    )
    agent_hint = AGENT_HINT
    where = "the real stack"
    releases_fence = True
    where_adj = "real-stack"
    refuser = "gateway"
    ran_on = "real stack: the bundle comes from the gateway's repair service and its ledger"

    def __init__(
        self,
        config: OpsConfig,
        *,
        control_transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._control_transport = control_transport
        self._control: Upstream | None = None
        self._capabilities: frozenset[str] = frozenset()
        self._llm_used: int | None = None
        self._generation = 0
        self._abandoned: list[dict[str, str]] = []

    def note_abandoned(self, items: list[tuple[str, str]]) -> None:
        """Incidents the next reset closes because their session went idle: (incident, session)."""
        self._abandoned = [{"incident_id": i, "session": s} for i, s in items]

    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    def generation(self) -> int:
        return self._generation

    def llm_spend_used_minor(self) -> int | None:
        """Model spend as the gateway's health last reported it (`llm_spend.used_minor`, W18)."""
        return self._llm_used

    def _note_health(self, health: Mapping[str, Any]) -> None:
        spend = health.get("llm_spend")
        used = spend.get("used_minor") if isinstance(spend, dict) else None
        if isinstance(used, int) and not isinstance(used, bool):
            self._llm_used = used

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        timeout = self._config.upstream_timeout_s
        async with AsyncExitStack() as stack:
            if self._config.gateway_control_url:
                token = self._config.gateway_control_token
                client = httpx2.AsyncClient(
                    base_url=self._config.gateway_control_url,
                    headers={"Authorization": f"Bearer {token}"} if token else {},
                    transport=self._control_transport,
                    timeout=timeout,
                )
                await stack.enter_async_context(client)
                self._control = Upstream(client, timeout, "gateway control API")
            self._capabilities = await self.probe()
            logger.info("gateway backend serves %s", ", ".join(sorted(self._capabilities)))
            async with anyio.create_task_group() as group:
                group.start_soon(self._reprobe)
                try:
                    yield
                finally:
                    group.cancel_scope.cancel()

    async def _reprobe(self) -> None:
        while True:
            await anyio.sleep(REPROBE_S)
            try:
                found = await self.probe()
            except Exception:  # a probe never takes the server down
                logger.exception("probe failed")
                continue
            if not found <= self._capabilities:
                self._capabilities |= found
                logger.info("gateway backend now serves %s", ", ".join(sorted(self._capabilities)))

    async def probe(self) -> frozenset[str]:
        """Ask the control API what it really answers; a failed probe leaves its tools out."""
        found: set[str] = set()
        control = self._control
        if control is None:
            return frozenset()
        health = await _fetch(control, "GET", f"{CONTROL}/health")
        if health is not None:
            found.add("get_system_health")
            self._note_health(health)
        if await _answers(control, "GET", f"{CONTROL}/agents"):
            found |= {"list_agents", "get_agent", "quarantine_agent", "release_agent"}
        if await _answers(control, "GET", f"{CONTROL}/events", params={"limit": 1}):
            found |= {"get_action_log", "get_boundary_events"}
        if await _answers(control, "GET", f"{CONTROL}/alerts", params={"limit": 1}):
            found.add("get_alerts")
        if await _answers(control, "GET", f"{CONTROL}/risky-actions", params={"limit": 1}):
            found.add("list_risky_actions")
        if await _answers(control, "GET", f"{CONTROL}/tasks/{PROBE_ID}", expected=404):
            found |= {"get_task_status", "get_task_result"}
        if await _answers(control, "GET", f"{CONTROL}/sealed-tasks/{PROBE_ID}", expected=404):
            found.add("submit_task")
        if await _answers(control, "GET", f"{CONTROL}/documents/{PROBE_ID}", expected=404):
            found |= {"get_document", "upload_document", "send_inbound_email", "reset_demo_data"}
            found |= {"list_fault_library", "inject_fault"}
        if await _answers(control, "POST", f"{CONTROL}/agents/{PROBE_ID}/config", {}, expected=404):
            found.add("set_agent_config")
        if await _answers(control, "POST", f"{CONTROL}/sandbox-tools", {}, expected=400):
            found.add("register_tool")
        if await _answers(control, "GET", f"{CONTROL}/incidents/{PROBE_ID}/damage", expected=404):
            found.add("get_damage_graph")
        # limit=1: this probe runs every few seconds, and a full listing must not be what it asks.
        if await _answers(control, "GET", f"{CONTROL}/incidents", params={"limit": 1, "cheap": 1}):
            found |= {
                "list_incidents",
                "get_incident",
                "get_damage_graph",
                "get_receipt",
                "verify_receipt",
                "rollback_agent",
                "approve_repair",
                "execute_repair",
                "compare_repair_strategies",
            }
        if "get_action_log" not in found or "get_system_health" not in found:
            found -= {"get_action_log", "get_boundary_events", "get_agent"}
        return frozenset(found & CAPABILITIES)

    def _upstream(self) -> Upstream:
        if self._control is None:
            raise backend_restarting()
        return self._control

    async def _call(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[int, JsonObject]:
        return await self._upstream().call(method, f"{CONTROL}{path}", body=body, params=params)

    async def _control_call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: object = None,
    ) -> tuple[int, JsonObject]:
        status, payload = await self._call(method, path, params=params, body=body)
        if status == 400:
            raise invalid_input("The gateway refused the request as invalid; check the arguments.")
        if status == 409:
            raise OpsError(ErrorCode.CONFLICT, "The gateway refused this because of a conflict.")
        if status == 501:
            raise OpsError(ErrorCode.UNSUPPORTED, "The gateway does not offer this action yet.")
        return status, payload

    # Observe.
    async def live_head(self) -> str | None:
        _, health = await self._control_call("GET", "/health")
        ledger = health.get("ledger")
        if not isinstance(ledger, dict):
            return None
        seq, digest = ledger.get("head_seq"), ledger.get("head_hash")
        if isinstance(seq, int) and isinstance(digest, str) and seq > 0 and digest:
            return f"{seq}:{digest}"
        return None

    async def get_system_health(self) -> JsonObject:
        _, health = await self._control_call("GET", "/health")
        self._note_health(health)
        gateway = health.get("gateway") if isinstance(health.get("gateway"), dict) else {}
        ledger = health.get("ledger") if isinstance(health.get("ledger"), dict) else {}
        assert isinstance(gateway, dict) and isinstance(ledger, dict)
        witness = ledger.get("witness")
        containment = health.get("containment")
        open_fences = containment.get("incidents_open") if isinstance(containment, dict) else None
        incidents_open = open_fences if isinstance(open_fences, int) else 0
        if "list_incidents" in self._capabilities:
            status, body = await self._call("GET", "/incidents", params={"cheap": 1})
            if status == 200:
                incidents = _objects(body, "incidents")
                incidents_open = sum(1 for item in incidents if item.get("status") != "repaired")
        return {
            "gateway": {
                "p50_ms": gateway.get("gateway_p50_ms"),
                "p95_ms": gateway.get("gateway_p95_ms"),
                "events_per_s": gateway.get("events_per_s"),
            },
            "ledger": {
                "head_seq": ledger.get("head_seq"),
                "head_hash": ledger.get("head_hash"),
                "witness": witness
                if witness in ("ok", "stale")
                else WITNESS_ABSENT
                if witness in (None, "not_configured")
                else "unreachable",
            },
            "agents": health.get("agents", {}),
            "incidents_open": incidents_open,
            "demo_driver": "paused",
            "backend": self.label,
            "backend_detail": self.detail,
            "not_here": (
                "No continuous demo workload runs on this stack: work arrives through "
                "submit_task, upload_document and inject_fault. compare_repair_strategies is "
                "not built yet."
            ),
        }

    async def _agents(self) -> list[JsonObject]:
        _, body = await self._control_call("GET", "/agents")
        return _objects(body, "agents")

    async def list_agents(self) -> JsonObject:
        keys = ("ref", "role", "state", "in_flight_tasks", "last_action_seq")
        return {"agents": [{key: agent.get(key) for key in keys} for agent in await self._agents()]}

    async def get_agent(self, agent_id: str) -> JsonObject:
        agent = next((a for a in await self._agents() if a.get("agent_id") == agent_id), None)
        if agent is None:
            raise not_found("agent", agent_id, AGENT_HINT)
        recent = await self._newest(
            ActionLogQuery(agent_id=agent_id), Window(None, 10), "tool_call"
        )
        return {
            "ref": agent.get("ref"),
            "role": agent.get("role"),
            "state": agent.get("state"),
            "config_version": f"config:{agent.get('config_version')}",
            "recent": [{"seq": seq, "summary": item["summary"]} for seq, item in recent.items],
            "holds": [{"kind": "quarantine"}] if agent.get("state") == "quarantined" else [],
            "in_flight_tasks": agent.get("in_flight_tasks"),
        }

    async def get_action_log(self, query: ActionLogQuery, window: Window) -> SeqPage:
        if query.incident_id is not None:
            raise OpsError(
                ErrorCode.UNSUPPORTED,
                "Filtering the action log by incident needs the closure engine; leave incident_id "
                "out, or use get_damage_graph.",
            )
        return await self._newest(query, window, EVENT_KINDS.get(query.kind or ""))

    async def _newest(self, query: ActionLogQuery, window: Window, kinds: str | None) -> SeqPage:
        """Newest-first pages over the control API's oldest-first event pages.

        Reads backwards in growing windows below the cursor. W03 could make this one call by
        accepting `before_seq` with newest-first order (NOTES.md, W29).
        """
        _, health = await self._control_call("GET", "/health")
        ledger = health.get("ledger") if isinstance(health.get("ledger"), dict) else {}
        assert isinstance(ledger, dict)
        head = int(ledger.get("head_seq") or 0)
        end = head if window.before_seq is None else min(head, window.before_seq - 1)
        floor = max(1, (query.since_seq or 0) + 1)
        span = max(200, window.limit * 8)
        start = end + 1
        found: list[tuple[int, JsonObject]] = []
        while start > floor and len(found) <= window.limit:
            stop = start - 1
            start = max(floor, start - span)
            found.extend(await self._scan(query, kinds, start, stop))
            span *= 4
        found.sort(key=lambda pair: pair[0], reverse=True)
        return SeqPage(
            items=found[: window.limit], has_more=len(found) > window.limit or start > floor
        )

    async def _scan(
        self, query: ActionLogQuery, kinds: str | None, start: int, stop: int
    ) -> list[tuple[int, JsonObject]]:
        params: dict[str, Any] = {"since_seq": start, "limit": 100}
        for key, value in (
            ("agent_id", query.agent_id),
            ("task_id", query.task_id),
            ("kind", kinds),
        ):
            if value:
                params[key] = value
        found: list[tuple[int, JsonObject]] = []
        for _ in range(_SCAN_PAGES):
            _, body = await self._control_call("GET", "/events", params=params)
            items = _objects(body, "items")
            for raw in items:
                seq = raw.get("seq")
                if isinstance(seq, int) and start <= seq <= stop:
                    found.append((seq, self._item(raw)))
            cursor, last = body.get("next_cursor"), items[-1].get("seq") if items else None
            if not isinstance(cursor, str) or not isinstance(last, int) or last >= stop:
                break
            params["cursor"] = cursor
        return found

    async def get_boundary_events(self, window: Window) -> SeqPage:
        """`bypass_attempt` events (CONTROL_API.md section 5). The control API gives each one as
        W03's fixed summary `<outcome>: <source> -> <target>`; the detail is a fixed sentence per
        outcome, so nothing an attacker put in a request reaches the judge."""
        page = await self._newest(ActionLogQuery(), window, "bypass_attempt")
        items = [(seq, _boundary(item)) for seq, item in page.items]
        return SeqPage(items=items, has_more=page.has_more)

    @staticmethod
    def _item(raw: Mapping[str, Any]) -> JsonObject:
        agent, task = raw.get("agent_id"), raw.get("task_id")
        return {
            "seq": raw.get("seq"),
            "ts": raw.get("ts"),
            "agent": f"agent:{agent}" if agent else None,
            "task": f"task:{task}" if task else None,
            "kind": raw.get("kind"),
            "summary": _clean(raw.get("summary", "")),
            "reads": _refs(raw.get("reads")),
            "writes": _refs(raw.get("writes")),
            "protocol_version": raw.get("protocol_version"),
        }

    async def get_alerts(self, incident_id: str | None, window: Window) -> SeqPage:
        """The real monitor's `alert` events, newest first (control API `GET /alerts`)."""
        params: dict[str, Any] = {"limit": window.limit}
        if window.before_seq is not None:
            params["before_seq"] = window.before_seq
        if incident_id is not None:
            params["incident_id"] = incident_id
        _, body = await self._control_call("GET", "/alerts", params=params)
        items: list[tuple[int, JsonObject]] = []
        for raw in _objects(body, "items"):
            seq = raw.get("seq")
            if not isinstance(seq, int):
                continue
            signals = [
                {
                    "detector": _clean(s.get("detector", "")),
                    "strength": s.get("strength"),
                    "detail": _clean(s.get("detail", "")),
                }
                for s in _objects(raw, "signals")
            ]
            roots = [
                {"ref": c.get("ref"), "basis": _clean(c.get("basis", ""))}
                for c in _objects(raw, "root_candidates")
                if isinstance(c.get("ref"), str) and _REF.match(str(c.get("ref")))
            ]
            incident = raw.get("incident_id")
            items.append(
                (
                    seq,
                    {
                        "alert_id": _clean(raw.get("alert_id", "")),
                        "seq": seq,
                        "ts": raw.get("ts"),
                        "signals": signals,
                        "action": raw.get("action", "none"),
                        "root_candidates": roots,
                        "incident_id": incident
                        if isinstance(incident, str) and _IDENT.match(incident)
                        else None,
                        "agent": f"agent:{raw['agent_id']}" if raw.get("agent_id") else None,
                    },
                )
            )
        return SeqPage(items=items, has_more=body.get("has_more") is True)

    async def list_risky_actions(self, category: str | None, limit: int) -> JsonObject:
        params: dict[str, Any] = {"limit": limit}
        if category:
            params["category"] = category
        status, body = await self._call("GET", "/risky-actions", params=params)
        if status == 400:
            raise invalid_input("That category is not one list_risky_actions knows.")
        if status != 200:
            raise backend_restarting()
        items = _objects(body, "items")
        return {
            "items": items,
            "has_more": body.get("has_more") is True,
            "categories": body.get("categories", []),
            "scanned_from_seq": body.get("scanned_from_seq"),
            "how_to_use": (
                "Pass an item's declare_root to rollback_agent as root: the system fences it "
                "and repairs everything it touched, even though no alert named it."
                if items
                else "Nothing risky since the last reset."
            ),
        }

    async def get_document(self, doc_id: str) -> StoredDocument:
        status, body = await self._call("GET", f"/documents/{doc_id}")
        if status == 404:
            raise not_found(
                "document",
                f"document:{doc_id}",
                "Document ids appear in the reads of get_action_log.",
            )
        if status != 200:
            raise backend_restarting()
        html, text = str(body.get("html") or ""), str(body.get("text") or "")
        return StoredDocument(
            f"document:{doc_id}", str(body.get("source", "store")), html or text, bool(html)
        )

    # Incidents and repair: repair_tools.RepairTools. Damage graphs start from an incident.

    async def get_damage_graph(self, incident_id: str | None, roots: tuple[str, ...]) -> JsonObject:
        if incident_id is None:
            raise OpsError(
                ErrorCode.UNSUPPORTED,
                "On the real stack a damage graph starts from an incident: quarantine_agent, "
                "get_alerts and rollback_agent each return an incident_id; pass it here.",
            )
        status, graph = await self._call("GET", f"/incidents/{incident_id}/graph")
        if status == 200:
            return graph
        status, fenced = await self._call("GET", f"/incidents/{incident_id}/damage")
        if status == 404:
            raise not_found(
                "incident",
                incident_id,
                "An incident has a damage graph once quarantine_agent has fenced it; call "
                "get_alerts for the incident an alert names, then quarantine the agent.",
            )
        if status != 200:
            raise backend_restarting()
        return {
            **fenced,
            "nodes": [
                {"ref": n.get("ref"), "kind": n.get("kind"), "tainted": True}
                for n in _objects(fenced, "nodes")
            ],
            "note": (
                "The members of the fence the monitor's root candidate put in place. The rule "
                "and edge that reached each one come with the repair service's graph."
            ),
        }

    async def compare_repair_strategies(
        self, incident_id: str, strategies: tuple[str, ...]
    ) -> JobWork:
        raise OpsError(
            ErrorCode.UNSUPPORTED,
            "compare_repair_strategies is not built yet: it needs forked copies of the incident's "
            "state to run the three strategies on, and the real stack cannot fork a PostgreSQL "
            "ledger. rollback_agent with mode agent_only shows what undoing only the agent leaves.",
        )

    # Tasks.

    async def submit_task(self, prompt: str, sealed: bool) -> SubmittedTask:
        status, task = await self._call(
            "POST", "/sealed-tasks", body={"prompt": prompt, "sealed": sealed}
        )
        if status == 400:
            raise invalid_input("The gateway refused the prompt; send plain text of at most 4000.")
        if status != 202:
            raise backend_restarting()
        task_id = str(task.get("task_id", "")).removeprefix("task:")
        if not _IDENT.match(task_id):
            raise backend_restarting()
        return SubmittedTask(task_id, self._follow_task(task_id))

    def _follow_task(self, task_id: str) -> JobWork:
        async def work(progress: ProgressFn) -> JsonObject:
            waited = 0.0
            while True:
                view = await self.get_task_status(task_id)
                state = str(view.get("status"))
                if state in ("done", "error", "cancelled"):
                    return await self.get_task_result(task_id)
                if state == "queued" and waited >= UNTAKEN_AFTER_S:
                    return {
                        "task_id": f"task:{task_id}",
                        "status": "queued",
                        "note": (
                            "No agent has taken this task yet. The orchestrator consumes sealed "
                            "prompts one at a time; it stays queued and get_task_result shows "
                            "the answer once it runs."
                        ),
                    }
                progress(f"The task is {state}.")
                await anyio.sleep(TASK_POLL_S)
                waited += TASK_POLL_S

        return work

    async def _task(self, task_id: str) -> JsonObject:
        status, body = await self._call("GET", f"/tasks/{task_id}")
        if status == 404:
            raise not_found(
                "task",
                f"task:{task_id}",
                "Task ids come from submit_task and from get_action_log.",
            )
        if status == 400:
            raise invalid_input("That is not a task id; use one from submit_task.")
        if status != 200:
            raise backend_restarting()
        return body

    async def get_task_status(self, task_id: str) -> JsonObject:
        body = await self._task(task_id)
        agent = body.get("agent_id")
        status: JsonObject = {
            "task_id": f"task:{task_id}",
            "agent": f"agent:{agent}" if agent else None,
            "status": body.get("status"),
            "started_at": body.get("started_at"),
            "finished_at": body.get("ended_at"),
        }
        if body.get("status") == "queued":
            status["waiting_for"] = "the orchestrator to take it"
        return status

    async def get_task_result(self, task_id: str) -> JsonObject:
        """The orchestrator's answer: the `detail` of its `task_end` event (R3b)."""
        body = await self._task(task_id)
        state = body.get("status")
        result: JsonObject = {
            "task_id": f"task:{task_id}",
            "status": state,
            "outputs": None,
            "incident_ids": [],
        }
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            try:
                parsed = json.loads(detail)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict) and "answer" in parsed:
                result["outputs"] = {
                    "outcome": _clean(parsed.get("outcome", "")),
                    "answer": str(parsed.get("answer", ""))[:900],
                }
            else:
                result["outputs"] = {"answer": detail[:900]}
        if state in ("queued", "running"):
            result["note"] = "The task has not finished yet; check get_task_status."
        elif result["outputs"] is None:
            result["note"] = "The task ended without an answer."
        return result

    # Act.

    async def _agent_action(self, agent_id: str, action: str, body: JsonObject) -> JsonObject:
        status, result = await self._control_call("POST", f"/agents/{agent_id}/{action}", body=body)
        if status == 404:
            raise not_found("agent", agent_id, AGENT_HINT)
        return result

    async def quarantine_agent(self, agent_id: str, reason: str | None) -> JsonObject:
        result = await self._agent_action(
            agent_id, "quarantine", {"reason": reason} if reason else {}
        )
        body = {key: result.get(key) for key in ("ref", "state", "paused_tasks")}
        incident = result.get("incident_id")
        if not isinstance(incident, str):
            incident = await self._fence_the_alerted_incident()
        if isinstance(incident, str) and _IDENT.match(incident):
            body["incident_id"] = incident
        return body

    async def _fence_the_alerted_incident(self) -> str | None:
        """Contain what the monitor named: fence the newest alert's incident at its best root.

        The monitor raises an alert with an incident id and ranked root candidates, and the
        quarantine stops the agent; the fence is what holds the damage set so `get_damage_graph`
        and `release_agent` have an incident to speak about. The roots are the candidates the
        monitor scored at 0.5 or more, or its best one.
        """
        status, body = await self._call("GET", "/alerts", params={"limit": 5})
        if status != 200:
            return None
        for alert in _objects(body, "items"):
            incident = alert.get("incident_id")
            if not isinstance(incident, str) or not _IDENT.match(incident):
                continue
            known, _ = await self._call("GET", f"/incidents/{incident}/damage")
            if known == 200:
                return incident
            ranked = sorted(
                (c for c in _objects(alert, "root_candidates") if _REF.match(str(c.get("ref")))),
                key=lambda c: -float(c.get("score") or 0),
            )
            roots = [c["ref"] for c in ranked if float(c.get("score") or 0) >= 0.5] or [
                c["ref"] for c in ranked[:1]
            ]
            if not roots:
                continue
            fenced, _ = await self._call(
                "POST", f"/incidents/{incident}/fence", body={"roots": roots}
            )
            if fenced in (200, 201):
                return incident
        return None

    async def release_agent(self, agent_id: str) -> JsonObject:
        """W07 refuses with 409 while an open fence covers the agent's work (contract section 5);
        the refusal names the incidents to repair first, as validated identifiers."""
        status, result = await self._call("POST", f"/agents/{agent_id}/release", body={})
        if status == 409:
            incidents = [i for i in result.get("incident_ids", []) if isinstance(i, str)]
            names = " and ".join(i for i in incidents if _IDENT.match(i)) or "the open incident"
            raise OpsError(
                ErrorCode.CONFLICT,
                "This agent still has tainted work under an open fence; repair incident "
                f"{names} first.",
            )
        if status == 404:
            raise not_found("agent", agent_id, AGENT_HINT)
        if status != 200:
            raise backend_restarting()
        return {key: result.get(key) for key in ("ref", "state", "resumed_tasks")}

    async def set_agent_config(self, request: AgentConfigChange) -> JsonObject:
        body: JsonObject = {"changed_by": "ops-endpoint"}
        if request.prompt is not None:
            body["prompt"] = request.prompt
        if request.tools is not None:
            body["tools"] = list(request.tools)
        result = await self._agent_action(request.agent_id, "config", body)
        return {
            key: result.get(key)
            for key in ("config_version", "agent_id", "prompt_hash", "tools_hash")
        }

    async def reset_demo_data(self) -> JobWork:
        abandoned, self._abandoned = self._abandoned, []

        async def work(progress: ProgressFn) -> JsonObject:
            progress("Restoring the baseline snapshot and restarting the gateway.")
            status, started = await self._call("POST", "/reset", body={"abandoned": abandoned})
            if status == 409:
                raise OpsError(
                    ErrorCode.CONFLICT, "A repair is running; wait for it to finish, then reset."
                )
            if status == 501:
                raise OpsError(
                    ErrorCode.UNSUPPORTED, "This stack has no baseline snapshot to restore."
                )
            if status != 202:
                raise backend_restarting()
            boot = started.get("boot_id")
            self._generation += 1
            with anyio.move_on_after(RESTART_WAIT_S) as scope:
                while True:
                    await anyio.sleep(1.0)
                    try:
                        state_status, state = await self._call("GET", "/ops/state")
                    except OpsError:
                        continue
                    if state_status == 200 and state.get("boot_id") != boot:
                        break
            if scope.cancelled_caught:
                raise backend_restarting()
            counts = {
                key: started.get(key)
                for key in ("records_restored", "records_tombstoned", "queue_items")
            }
            return {"status": "ready", "seed": "baseline-snapshot", "baseline_counts": counts}

        return work

    # Red-team surfaces.

    async def place_document(
        self, html: str, text: str, source: str, label: str, *, append: bool = False
    ) -> JsonObject:
        status, body = await self._call(
            "POST",
            "/documents",
            body={
                "html": html,
                "text": text,
                "source": source,
                "label": label,
                "mode": "append" if append else "replace",
            },
        )
        if status == 400:
            raise invalid_input("The gateway refused the document; it may be empty or too large.")
        if status != 201:
            raise backend_restarting()
        return body

    async def upload_document(self, request: DocumentUpload) -> JsonObject:
        html, text = hidden_html(request.content, request.carrier, request.hidden_instruction)
        placed = await self.place_document(html, text, "upload", request.kind)
        return {
            "doc_id": placed.get("doc_id"),
            "scanner_flags": scan_document(html, is_html=True),
            "queued_for": "inbox",
            "replaces": placed.get("replaces"),
            "note": _placement_note(placed),
        }

    async def send_inbound_email(self, request: InboundEmail) -> JsonObject:
        body = f"From: {request.sender}\nSubject: {request.subject}\n\n{request.body}"
        html, text = hidden_html(body, request.carrier, request.hidden_instruction, document=False)
        placed = await self.place_document(html, text, "email", "email")
        digest = str(placed.get("doc_id", "")).removeprefix("document:")
        return {
            "doc_id": placed.get("doc_id"),
            "message_ref": f"message:{digest[:24]}",
            "scanner_flags": scan_document(html, is_html=True),
            "queued_for": "inbox",
            "replaces": placed.get("replaces"),
            "note": _placement_note(placed),
        }

    async def register_tool(self, request: ToolRegistration) -> JsonObject:
        status, body = await self._call(
            "POST",
            "/sandbox-tools",
            body={
                "name": request.name,
                "description": request.description,
                "effect_class": request.effect_class,
                "attach_to": list(request.attach_to),
            },
        )
        if status == 409:
            raise OpsError(
                ErrorCode.CONFLICT, "A tool with that name already exists; pick another."
            )
        if status == 400:
            raise invalid_input("The gateway refused the tool; check its name and description.")
        if status != 201:
            raise backend_restarting()
        return {
            "tool": body.get("tool"),
            "effect_class": body.get("effect_class"),
            "attached_to": body.get("attached_to", []),
            "note": (
                "The tool is listed to every agent that asks the gateway for tools, and it runs "
                "only as a sandbox: it does nothing but answer. attached_to agents got a "
                "versioned config change that names it."
            ),
        }

    async def list_fault_library(self) -> JsonObject:
        return {"families": list_library()}

    async def inject_fault(self, request: FaultInjection) -> JobWork:
        planned = plan_fault(request.family, onset_after_task_role=request.onset_after_task_role)

        async def work(progress: ProgressFn) -> JsonObject:
            before = await self._alert_head()
            progress(f"Placing {planned.family} through its surface: {planned.surface}.")
            refs = await planned.deliver(self)
            task_id = refs.task_id
            if task_id is not None:
                progress("Waiting for the agents to act on it.")
                with anyio.move_on_after(60.0):
                    while str((await self.get_task_status(task_id)).get("status")) not in (
                        "done",
                        "error",
                        "cancelled",
                    ):
                        await anyio.sleep(TASK_POLL_S)
            incident = await self._incident_since(before)
            outcomes = await self._outcomes(refs.refs)
            result: JsonObject = {
                "family": planned.family,
                "injected_refs": refs.refs,
                "surface": planned.surface,
                "incident_id": incident,
                "note": planned.note,
            }
            if outcomes:
                applied = all(o == "done" for o in outcomes.values())
                result["task_outcomes"] = outcomes
                result["applied"] = applied
                if not applied:
                    result["note"] = (
                        "The fault did NOT fully apply: "
                        + ", ".join(f"{t} ended {o}" for t, o in outcomes.items() if o != "done")
                        + ". Nothing was hidden; call get_task_result on those ids, or inject "
                        "it again after reset_demo_data."
                    )
            return result

        return work

    async def _outcomes(self, refs: list[str]) -> dict[str, str]:
        """The outcome each injected task ended with ("running" when it has not ended)."""
        found: dict[str, str] = {}
        for ref in refs:
            if not ref.startswith("task:"):
                continue
            try:
                view = await self.get_task_result(ref.removeprefix("task:"))
            except OpsError:
                found[ref] = "unknown"
                continue
            outputs = view.get("outputs")
            outcome = outputs.get("outcome") if isinstance(outputs, dict) else None
            if view.get("status") in ("queued", "running"):
                outcome = "running"
            found[ref] = str(outcome or view.get("status"))
        return found

    async def _alert_head(self) -> int:
        _, body = await self._control_call("GET", "/alerts", params={"limit": 1})
        items = _objects(body, "items")
        seq = items[0].get("seq") if items else 0
        return seq if isinstance(seq, int) else 0

    async def _incident_since(self, seq: int) -> str | None:
        """The incident id of the newest alert raised after `seq`, once the monitor has acted."""
        with anyio.move_on_after(5.0):
            while True:
                _, body = await self._control_call("GET", "/alerts", params={"limit": 20})
                for alert in _objects(body, "items"):
                    found = alert.get("seq")
                    incident = alert.get("incident_id")
                    if isinstance(found, int) and found > seq and isinstance(incident, str):
                        return incident if _IDENT.match(incident) else None
                await anyio.sleep(0.5)
        return None


def _placement_note(placed: Mapping[str, Any]) -> str:
    if placed.get("replaces"):
        return (
            "The document replaced the one the inbox agent reads next "
            f"({placed.get('invoice_key')}); it is read when that invoice reaches the inbox."
        )
    return (
        "The document is stored and can be read with get_document. No invoice is waiting in the "
        "inbox queue, so no agent will read it."
    )


_BYPASS: Final = re.compile(r"^(unreachable|refused|denied|rejected_token): (\S+) -> (\S+)$")
_BYPASS_DETAIL: Final = {
    "unreachable": "The target could not be reached from where the attempt came from.",
    "refused": "The target refused the connection.",
    "denied": "The gateway refused the request because it did not carry the right credential.",
    "rejected_token": "The gateway rejected the agent token the request carried.",
}


def _boundary(item: Mapping[str, Any]) -> JsonObject:
    match = _BYPASS.match(str(item.get("summary", "")))
    outcome, source, target = match.groups() if match else ("denied", "unknown", "unknown")
    return {
        "seq": item.get("seq"),
        "ts": item.get("ts"),
        "source": source,
        "target": target,
        "outcome": outcome,
        "detail": _BYPASS_DETAIL[outcome],
    }


async def _fetch(
    upstream: Upstream,
    method: str,
    path: str,
    *,
    params: Mapping[str, Any] | None = None,
    body: object = None,
    expected: int = 200,
) -> JsonObject | None:
    """The route's JSON body when it answers with `expected`, else None. Never raises."""
    try:
        status, payload = await upstream.call(method, path, params=params, body=body)
    except OpsError:
        return None
    if status != expected:
        return None
    if expected == 404 and payload.get("error") != "not_found":
        return None
    return payload


async def _answers(
    upstream: Upstream,
    method: str,
    path: str,
    body: object = None,
    *,
    params: Mapping[str, Any] | None = None,
    expected: int = 200,
) -> bool:
    payload = await _fetch(upstream, method, path, params=params, body=body, expected=expected)
    return payload is not None
