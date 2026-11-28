"""The gateway adapter: tools appear only for routes that answer, and upstream faults stay plain.

The control API double follows the routes and shapes of W03's `control_api.py` (oldest-first
`/events` pages with `seq:<n>` cursors); the console double serves the contract fixture the way
contracts/console_api.md describes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest

from rippleback.ops.backend import ActionLogQuery
from rippleback.ops.config import OpsConfig
from rippleback.ops.envelope import ErrorCode, OpsError
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.pagination import Window
from rippleback.ops.server import OpsServer

REPO = Path(__file__).resolve().parents[2]
RECEIPT = json.loads(
    (REPO / "contracts" / "fixtures" / "receipt" / "receipt_inc_0007.json").read_text("utf-8")
)
CONFIG = OpsConfig(
    backend="gateway",
    gateway_control_url="http://gateway:8081",
    gateway_control_token="ops-service-credential",
    console_api_url="http://gateway:8080",
    upstream_timeout_s=2.0,
)
EVENTS = [
    {
        "seq": seq,
        "ts": "2026-11-28T09:00:00Z",
        "agent_id": "payments" if seq % 2 else "matcher",
        "task_id": f"t{seq // 10}",
        "kind": "tool_call" if seq % 3 else "write",
        "summary": f"call {seq} <script>x</script>",
        "reads": [f"version:v{seq}", "not a ref"],
        "writes": [],
        "protocol_version": "2026-07-28",
    }
    for seq in range(1, 251)
]
AGENTS = [
    {
        "agent_id": name,
        "ref": f"agent:{name}",
        "role": name,
        "state": "running",
        "in_flight_tasks": 0,
        "last_action_seq": 250,
        "config_version": f"{name}.v1",
    }
    for name in ("matcher", "payments")
]

Handler = Callable[[httpx2.Request], httpx2.Response]


def _json(status: int, body: object) -> httpx2.Response:
    return httpx2.Response(status, json=body)


def control_api(token: str = "ops-service-credential", *, broken: bool = False) -> Handler:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.headers.get("authorization") != f"Bearer {token}":
            return _json(401, {"error": "unauthorized", "message": "control credential required"})
        if broken:
            return _json(500, {"error": "internal"})
        path, query = request.url.path, request.url.params
        if path == "/control/v1/health":
            return _json(
                200,
                {
                    "status": "ok",
                    "gateway": {"gateway_p50_ms": 1.5, "gateway_p95_ms": 4.0, "events_per_s": 2.5},
                    "ledger": {"head_seq": 250, "head_hash": "a" * 64, "witness": "not_configured"},
                    "agents": {"running": 2, "quarantined": 0, "frozen": 0},
                },
            )
        if path == "/control/v1/agents":
            return _json(200, {"agents": AGENTS})
        if path == "/control/v1/events":
            start = max(int(query.get("since_seq") or 1), int(query.get("cursor", "seq:0")[4:]) + 1)
            kinds = set(filter(None, query.get("kind", "").split(",")))
            agent = query.get("agent_id")
            items = [
                event
                for event in EVENTS
                if event["seq"] >= start
                and (not kinds or event["kind"] in kinds)
                and (agent is None or event["agent_id"] == agent)
            ][: int(query.get("limit") or 20)]
            cursor = f"seq:{items[-1]['seq']}" if items and items[-1]["seq"] < 250 else None
            return _json(200, {"items": items, "next_cursor": cursor, "returned": len(items)})
        parts = path.split("/")
        if len(parts) == 6 and parts[3] == "agents" and request.method == "POST":
            agent_id, action = parts[4], parts[5]
            if agent_id not in {a["agent_id"] for a in AGENTS}:
                return _json(404, {"error": "not_found", "message": "no agent with that id"})
            if action == "quarantine":
                return _json(
                    200, {"ref": f"agent:{agent_id}", "state": "quarantined", "paused_tasks": []}
                )
            if action == "release":
                return _json(
                    200, {"ref": f"agent:{agent_id}", "state": "running", "resumed_tasks": []}
                )
            if action == "config":
                return _json(201, {"config_version": "config:c-1", "agent_id": agent_id})
        return _json(404, {"error": "not_found", "message": "route not found"})

    return handle


def console_api(request: httpx2.Request) -> httpx2.Response:
    path, incident = request.url.path, RECEIPT["incident_id"]
    summary = {
        "incident_id": incident,
        "status": "awaiting_approval",
        "log_range": RECEIPT["log_range"],
        "roots": RECEIPT["roots"],
        "stopwatch": RECEIPT["stopwatch"],
        "counts": RECEIPT["counts"],
    }
    if path == "/incidents":
        return _json(200, {"incidents": [summary]})
    if path == f"/incidents/{incident}/graph":
        members = RECEIPT["damage_set"]["members"]
        nodes = [
            {"ref": m["ref"], "rule": m["rule"], "via": m["via"], "tainted": True} for m in members
        ]
        return _json(
            200,
            {
                "incident_id": incident,
                "roots": [r["ref"] for r in RECEIPT["roots"]],
                "nodes": nodes,
                "edges": [],
            },
        )
    if path == "/preview":
        return _json(200, {"incident_id": incident, "counts": RECEIPT["counts"]})
    if path == "/receipt":
        return _json(200, RECEIPT)
    return _json(404, {"error": {"code": "NOT_FOUND", "message": "route not found"}})


def _backend(
    control: Handler | None, console: Handler | None, config: OpsConfig = CONFIG
) -> GatewayBackend:
    return GatewayBackend(
        config,
        control_transport=httpx2.MockTransport(control) if control else None,
        console_transport=httpx2.MockTransport(console) if console else None,
    )


def _unreachable(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("connection refused", request=request)


def run(backend: GatewayBackend, check: Callable[[GatewayBackend], Any]) -> None:
    async def main() -> None:
        async with backend.running():
            await check(backend)

    anyio.run(main)


def test_only_answering_routes_become_tools() -> None:
    async def check(backend: GatewayBackend) -> None:
        assert backend.capabilities() == {
            "get_system_health",
            "list_agents",
            "get_agent",
            "quarantine_agent",
            "release_agent",
            "get_action_log",
            "get_boundary_events",
            "set_agent_config",
            "list_incidents",
            "get_incident",
            "get_damage_graph",
            "get_receipt",
        }
        names = {tool.name for tool in OpsServer(CONFIG, backend).tools()}
        assert "rollback_agent" not in names and "submit_task" not in names
        assert "get_job" not in names, "no async tool is backed yet"

    run(_backend(control_api(), console_api), check)


@pytest.mark.parametrize(
    ("control", "console"),
    [(_unreachable, _unreachable), (control_api(token="other"), None), (None, None)],
    ids=["unreachable", "wrong-credential", "unconfigured"],
)
def test_a_gateway_that_does_not_answer_registers_nothing(
    control: Handler | None, console: Handler | None
) -> None:
    async def check(backend: GatewayBackend) -> None:
        assert backend.capabilities() == frozenset()
        assert OpsServer(CONFIG, backend).tools() == []

    config = CONFIG if control else replace(CONFIG, gateway_control_url=None, console_api_url=None)
    run(_backend(control, console, config), check)


def test_action_log_reads_newest_first_and_relays_only_refs_and_clean_summaries() -> None:
    async def check(backend: GatewayBackend) -> None:
        first = await backend.get_action_log(ActionLogQuery(), Window(None, 20))
        seqs = [seq for seq, _ in first.items]
        assert seqs == list(range(250, 230, -1)) and first.has_more
        second = await backend.get_action_log(ActionLogQuery(), Window(seqs[-1], 20))
        assert second.items[0][0] == 230
        item = first.items[0][1]
        assert item["reads"] == ["version:v250"]
        assert "<" not in item["summary"], "no markup survives relaying"
        writes = await backend.get_action_log(
            ActionLogQuery(kind="write", agent_id="payments"), Window(None, 5)
        )
        assert all(i["kind"] == "write" and i["agent"] == "agent:payments" for _, i in writes.items)
        with pytest.raises(OpsError) as caught:
            await backend.get_action_log(ActionLogQuery(incident_id="inc_1"), Window(None, 5))
        assert caught.value.code is ErrorCode.UNSUPPORTED

    run(_backend(control_api(), None), check)


def test_incident_tools_follow_the_console_contract() -> None:
    async def check(backend: GatewayBackend) -> None:
        page = await backend.list_incidents(Window(None, 20))
        assert [item["incident_id"] for _, item in page.items] == ["inc_0007"]
        incident = await backend.get_incident("inc_0007")
        assert incident["counts"] == RECEIPT["counts"]
        graph = await backend.get_damage_graph("inc_0007", ())
        assert {node["ref"] for node in graph["nodes"]} == {
            m["ref"] for m in RECEIPT["damage_set"]["members"]
        }
        assert graph["preview"] == RECEIPT["counts"]
        assert (await backend.get_receipt("inc_0007"))["signature"] == RECEIPT["signature"]
        with pytest.raises(OpsError) as caught:
            await backend.get_receipt("inc_9999")
        assert caught.value.code is ErrorCode.NOT_FOUND
        health = await backend.get_system_health()
        assert health["incidents_open"] == 1
        assert health["ledger"]["witness"] == "unreachable"
        assert backend.llm_spend_used_minor() is None, "W03's health reports no model spend yet"

    run(_backend(control_api(), console_api), check)


def test_model_spend_is_read_from_the_gateway_health() -> None:
    plain = control_api()

    def with_spend(request: httpx2.Request) -> httpx2.Response:
        response = plain(request)
        if request.url.path == "/control/v1/health":
            body = response.json()
            body["llm_spend"] = {"used_minor": 1250, "cap_minor": 1000, "currency": "USD"}
            return _json(200, body)
        return response

    async def check(backend: GatewayBackend) -> None:
        assert backend.llm_spend_used_minor() == 1250

    run(_backend(with_spend, None), check)


def test_upstream_faults_reach_the_judge_as_plain_envelopes() -> None:
    fault: dict[str, str | None] = {"mode": None}
    healthy, broken = control_api(), control_api(broken=True)

    def flaky(request: httpx2.Request) -> httpx2.Response:
        if fault["mode"] == "connect":
            raise httpx2.ConnectError("connection refused", request=request)
        if fault["mode"] == "500":
            return broken(request)
        if fault["mode"] == "401":
            return control_api(token="rotated")(request)
        return healthy(request)

    async def main() -> None:
        backend = _backend(flaky, None)
        async with backend.running():
            server = OpsServer(CONFIG, backend)
            missing = await server.call("quarantine_agent", {"agent_id": "nobody"})
            assert missing.structured_content["error"] == "not_found"
            for mode in ("500", "connect", "401"):
                fault["mode"] = mode
                result = await server.call("list_agents", {})
                assert result.is_error, mode
                assert result.structured_content == {
                    "error": "backend_restarting",
                    "message": "The demo backend is busy restarting; try again in a few seconds.",
                    "retryable": True,
                }

    anyio.run(main)
