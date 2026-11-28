"""The ops backend over the real gateway: W03's control API and the console REST API.

The ops server holds the control API's credential (`RB_CONTROL_TOKEN`, the value the gateway
holds), and the API listens on ops_net only; the judge-facing hop stays authless (addendum 1.1). At
start the adapter probes both surfaces and serves exactly the tools whose routes answered, so a
route that is missing, unconfigured or still `501` never reaches `tools/list` (decision OPS-03).
Every upstream call has a deadline, and anything but a clean answer becomes a plain error. A 401
from the gateway means the ops credential is wrong: the judge sees `backend_restarting`, never a
permission error, and the ops log says which credential to fix.

Routes used, as W03's branch defines them: `GET /control/v1/health`, `GET /control/v1/agents`,
`GET /control/v1/events`, `POST /control/v1/agents/{id}/quarantine|release|config`. From
contracts/console_api.md: `GET /incidents`, `GET /incidents/{id}/graph`, `GET /preview`,
`GET /receipt`. Rollback, approval and execution wait for W08; sealed tasks wait for W16's
orchestrator, without which a submitted task would never finish.
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Final

import anyio
import httpx2

from .backend import ActionLogQuery, AgentConfigChange, OpsBackend
from .config import OpsConfig
from .envelope import ErrorCode, JsonObject, OpsError, backend_restarting, invalid_input, not_found
from .pagination import SeqPage, Window

logger = logging.getLogger("rippleback.ops.gateway")

CONTROL: Final = "/control/v1"
PROBE_ID: Final = "ops-probe-0"
AGENT_HINT: Final = "Call list_agents for the current agent ids."
INCIDENT_HINT: Final = "Call list_incidents for the current incident ids."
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


class GatewayBackend(OpsBackend):
    label = "Rippleback gateway: control API and console REST API"

    def __init__(
        self,
        config: OpsConfig,
        *,
        control_transport: httpx2.AsyncBaseTransport | None = None,
        console_transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transports = (control_transport, console_transport)
        self._control: Upstream | None = None
        self._console: Upstream | None = None
        self._capabilities: frozenset[str] = frozenset()
        self._llm_used: int | None = None

    def capabilities(self) -> frozenset[str]:
        return self._capabilities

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
        control_transport, console_transport = self._transports
        async with AsyncExitStack() as stack:
            if self._config.gateway_control_url:
                token = self._config.gateway_control_token
                client = httpx2.AsyncClient(
                    base_url=self._config.gateway_control_url,
                    headers={"Authorization": f"Bearer {token}"} if token else {},
                    transport=control_transport,
                    timeout=timeout,
                )
                await stack.enter_async_context(client)
                self._control = Upstream(client, timeout, "gateway control API")
            if self._config.console_api_url:
                client = httpx2.AsyncClient(
                    base_url=self._config.console_api_url,
                    transport=console_transport,
                    timeout=timeout,
                )
                await stack.enter_async_context(client)
                self._console = Upstream(client, timeout, "console API")
            self._capabilities = await self.probe()
            logger.info("gateway backend serves %s", ", ".join(sorted(self._capabilities)))
            yield

    async def probe(self) -> frozenset[str]:
        """Ask each surface what it really answers; a failed probe leaves its tools out."""
        found: set[str] = set()
        control, console = self._control, self._console
        if control is not None:
            health = await _fetch(control, "GET", f"{CONTROL}/health")
            if health is not None:
                found.add("get_system_health")
                self._note_health(health)
            if await _answers(control, "GET", f"{CONTROL}/agents"):
                found |= {"list_agents", "get_agent", "quarantine_agent", "release_agent"}
            if await _answers(control, "GET", f"{CONTROL}/events", params={"limit": 1}):
                found |= {"get_action_log", "get_boundary_events"}
            config_route = f"{CONTROL}/agents/{PROBE_ID}/config"
            if await _answers(control, "POST", config_route, body={}, expected=404):
                found.add("set_agent_config")
        if console is not None and await _answers(console, "GET", "/incidents"):
            found |= {"list_incidents", "get_incident", "get_damage_graph", "get_receipt"}
        if "get_action_log" not in found or "get_system_health" not in found:
            found -= {"get_action_log", "get_boundary_events", "get_agent"}
        return frozenset(found)

    def _upstream(self, upstream: Upstream | None) -> Upstream:
        if upstream is None:
            raise backend_restarting()
        return upstream

    async def _control_call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: object = None,
    ) -> tuple[int, JsonObject]:
        upstream = self._upstream(self._control)
        status, payload = await upstream.call(method, f"{CONTROL}{path}", params=params, body=body)
        if status == 400:
            raise invalid_input("The gateway refused the request as invalid; check the arguments.")
        if status == 409:
            raise OpsError(ErrorCode.CONFLICT, "The gateway refused this because of a conflict.")
        if status == 501:
            raise OpsError(ErrorCode.UNSUPPORTED, "The gateway does not offer this action yet.")
        return status, payload

    # Observe.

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
            incidents = await self._incidents()
            incidents_open = sum(1 for item in incidents if item.get("status") != "verified")
        return {
            "gateway": {
                "p50_ms": gateway.get("gateway_p50_ms"),
                "p95_ms": gateway.get("gateway_p95_ms"),
                "events_per_s": gateway.get("events_per_s"),
            },
            "ledger": {
                "head_seq": ledger.get("head_seq"),
                "head_hash": ledger.get("head_hash"),
                "witness": witness if witness in ("ok", "stale") else "unreachable",
            },
            "agents": health.get("agents", {}),
            "incidents_open": incidents_open,
            "demo_driver": "paused",
            "backend": self.label,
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

    # Incidents, from the console REST API.

    async def _incidents(self) -> list[JsonObject]:
        _, body = await self._upstream(self._console).call("GET", "/incidents")
        return _objects(body, "incidents")

    async def _incident(self, incident_id: str) -> JsonObject:
        incidents = await self._incidents()
        incident = next((i for i in incidents if i.get("incident_id") == incident_id), None)
        if incident is None:
            raise not_found("incident", incident_id, INCIDENT_HINT)
        return incident

    @staticmethod
    def _summary(incident: Mapping[str, Any]) -> JsonObject:
        return {
            "incident_id": incident.get("incident_id"),
            "roots": [root.get("ref") for root in _objects(incident, "roots")],
            "status": incident.get("status"),
            "stopwatch": incident.get("stopwatch"),
            "counts": incident.get("counts"),
        }

    async def list_incidents(self, window: Window) -> SeqPage:
        ordered: list[tuple[int, JsonObject]] = []
        for incident in await self._incidents():
            log_range = incident.get("log_range")
            seq = log_range.get("to_seq") if isinstance(log_range, dict) else None
            ordered.append((seq if isinstance(seq, int) else 0, self._summary(incident)))
        ordered.sort(key=lambda pair: pair[0], reverse=True)
        kept = [
            pair for pair in ordered if window.before_seq is None or pair[0] < window.before_seq
        ]
        return SeqPage(items=kept[: window.limit], has_more=len(kept) > window.limit)

    async def get_incident(self, incident_id: str) -> JsonObject:
        return self._summary(await self._incident(incident_id))

    async def get_damage_graph(self, incident_id: str | None, roots: tuple[str, ...]) -> JsonObject:
        if incident_id is None:
            raise OpsError(
                ErrorCode.UNSUPPORTED,
                "A preview from named roots needs the closure engine; give an incident_id instead.",
            )
        await self._incident(incident_id)
        console = self._upstream(self._console)
        _, graph = await console.call("GET", f"/incidents/{incident_id}/graph")
        _, preview = await console.call("GET", "/preview", params={"incident_id": incident_id})
        return {
            "incident_id": incident_id,
            "roots": graph.get("roots", []),
            "nodes": _objects(graph, "nodes"),
            "edges": _objects(graph, "edges"),
            "preview": preview.get("counts", {}),
        }

    async def get_receipt(self, incident_id: str) -> JsonObject:
        await self._incident(incident_id)
        console = self._upstream(self._console)
        _, receipt = await console.call("GET", "/receipt", params={"incident_id": incident_id})
        return receipt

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
        if isinstance(incident, str) and _IDENT.match(incident):
            body["incident_id"] = incident
        return body

    async def release_agent(self, agent_id: str) -> JsonObject:
        """W07 refuses with 409 while an open fence covers the agent's work (contract section 5);
        the refusal names the incidents to repair first, as validated identifiers."""
        upstream = self._upstream(self._control)
        path = f"{CONTROL}/agents/{agent_id}/release"
        status, result = await upstream.call("POST", path, body={})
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
    *,
    params: Mapping[str, Any] | None = None,
    body: object = None,
    expected: int = 200,
) -> bool:
    payload = await _fetch(upstream, method, path, params=params, body=body, expected=expected)
    return payload is not None
