"""The gateway adapter against the merged W03 gateway itself, in process.

`build_gateway` from `rippleback.gateway` with W01's in-memory ledger; the ops adapter talks to its
control listener over ASGI exactly as it would over ops_net. This checks the routes, shapes and
credentials of the real control API, not a double of it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace

import anyio
import httpx2

from rippleback.gateway.app import build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.ops.backend import ActionLogQuery
from rippleback.ops.config import OpsConfig
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.pagination import Window
from rippleback.ops.server import OpsServer

TOKEN = "ops-live-test-credential"
CONTROL_URL = "http://gateway-control:8081"
CONFIG = OpsConfig(
    backend="gateway",
    gateway_control_url=CONTROL_URL,
    gateway_control_token=TOKEN,
    upstream_timeout_s=5.0,
)
EXPECTED = {
    "get_system_health",
    "list_agents",
    "get_agent",
    "quarantine_agent",
    "release_agent",
    "get_action_log",
    "get_boundary_events",
    "list_risky_actions",
    "set_agent_config",
    "get_alerts",
    "get_task_status",
    "get_task_result",
    "submit_task",
    "register_tool",
    "get_damage_graph",
}


@asynccontextmanager
async def live_gateway() -> AsyncIterator[httpx2.ASGITransport]:
    gateway = build_gateway(GatewaySettings(control_token=TOKEN, seed="ops-live"))
    async with gateway.running():
        transport = httpx2.ASGITransport(app=gateway.asgi, client=("10.30.0.2", 50000))
        async with httpx2.AsyncClient(
            transport=transport, base_url=CONTROL_URL, headers={"Authorization": f"Bearer {TOKEN}"}
        ) as control:
            for agent in ("matcher", "payments"):
                issued = await control.post(
                    "/control/v1/tokens", json={"agent_id": agent, "role": agent}
                )
                assert issued.status_code == 201, issued.text
                started = await control.post(f"/control/v1/agents/{agent}/tasks", json={})
                assert started.status_code == 201, started.text
        yield transport


def test_the_adapter_serves_exactly_what_the_merged_gateway_answers() -> None:
    async def main() -> None:
        async with live_gateway() as transport:
            backend = GatewayBackend(CONFIG, control_transport=transport)
            async with backend.running():
                assert backend.capabilities() == EXPECTED
                server = OpsServer(CONFIG, backend)
                assert {tool.name for tool in server.tools()} == EXPECTED | {"get_job"}

                agents = (await server.call("list_agents", {})).structured_content
                assert [a["ref"] for a in agents["agents"]] == ["agent:matcher", "agent:payments"]
                assert all(a["state"] == "running" for a in agents["agents"])

                held = await server.call("quarantine_agent", {"agent_id": "payments"})
                assert held.is_error is False
                assert held.structured_content["state"] == "quarantined"
                health = (await server.call("get_system_health", {})).structured_content
                assert health["agents"]["quarantined"] == 1
                assert len(health["ledger"]["head_hash"]) == 64
                back = await server.call("release_agent", {"agent_id": "agent:payments"})
                assert back.structured_content["state"] == "running"

                ghost = await server.call("quarantine_agent", {"agent_id": "ghost"})
                assert ghost.structured_content["error"] == "not_found"
                ghost_release = await server.call("release_agent", {"agent_id": "ghost"})
                assert ghost_release.structured_content["error"] == "not_found"

                changed = await server.call(
                    "set_agent_config", {"agent_id": "matcher", "prompt": "Match carefully."}
                )
                assert changed.is_error is False
                assert changed.structured_content["config_version"].startswith("config:")

                log = (await server.call("get_action_log", {"limit": 10})).structured_content
                kinds = [item["kind"] for item in log["items"]]
                assert kinds[:2] == ["alert", "config_change"], (
                    "newest first, with the advisory alert"
                )
                assert kinds.count("task_start") == 2
                seqs = [item["seq"] for item in log["items"]]
                assert seqs == sorted(seqs, reverse=True)
                starts = await backend.get_action_log(
                    ActionLogQuery(kind="task_start", agent_id="payments"), Window(None, 5)
                )
                assert [item["agent"] for _, item in starts.items] == ["agent:payments"]

    anyio.run(main)


def test_release_is_refused_in_plain_words_while_a_fence_covers_the_agent() -> None:
    """W07: a fence rooted at an agent's tasks blocks its release until the incident is repaired."""

    async def main() -> None:
        async with live_gateway() as transport:
            async with httpx2.AsyncClient(
                transport=transport,
                base_url=CONTROL_URL,
                headers={"Authorization": f"Bearer {TOKEN}"},
            ) as control:
                fence = await control.post(
                    "/control/v1/incidents/inc-ops-1/fence", json={"agent_id": "payments"}
                )
                assert fence.status_code == 201, fence.text
            backend = GatewayBackend(CONFIG, control_transport=transport)
            async with backend.running():
                server = OpsServer(CONFIG, backend)
                held = await server.call("quarantine_agent", {"agent_id": "payments"})
                assert held.is_error is False
                assert held.structured_content["state"] == "quarantined"
                health = (await server.call("get_system_health", {})).structured_content
                assert health["incidents_open"] == 1
                refused = await server.call("release_agent", {"agent_id": "payments"})
                assert refused.is_error is True
                assert refused.structured_content == {
                    "error": "conflict",
                    "message": "This agent still has tainted work under an open fence; repair "
                    "incident inc-ops-1 first.",
                    "retryable": False,
                }
                other = await server.call("release_agent", {"agent_id": "matcher"})
                assert other.structured_content["state"] == "running"

    anyio.run(main)


def test_a_wrong_credential_registers_nothing_and_the_gateway_records_it() -> None:
    async def main() -> None:
        async with live_gateway() as transport:
            wrong = GatewayBackend(
                replace(CONFIG, gateway_control_token="not-the-credential"),
                control_transport=transport,
            )
            async with wrong.running():
                assert wrong.capabilities() == frozenset()
                assert OpsServer(CONFIG, wrong).tools() == []
            right = GatewayBackend(CONFIG, control_transport=transport)
            async with right.running():
                server = OpsServer(CONFIG, right)
                page = (await server.call("get_boundary_events", {})).structured_content
                assert page["returned"] >= 1
                event = page["items"][0]
                assert event["outcome"] == "denied"
                assert event["target"] == "gateway-control"
                assert event["detail"].startswith("The gateway refused the request")
                assert set(event) == {"seq", "ts", "source", "target", "outcome", "detail"}

    anyio.run(main)
