"""R12: kill each backend service in turn while an MCP client calls every tool (in process).

The real gateway, store, effect server and LLM proxy run over loopback as in `test_ops_judge_session`
(scripted model, no monitor). Each service is put in two failure states in turn, "down" (refuses
every request) and "hang" (accepts and never answers), while a judge's client calls every tool the
server lists. Every call must come back inside its deadline with a result or a plain error that
names no stack frame, and the first call after the service returns must work, with no restart of
the ops server. Postgres, the consumer, the agent containers and Caddy are covered by the compose
healthchecks, restart policies and the watchdog (`test_prod_hardening.py`), not here.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from opshelp import JUDGE_ORIGIN, PUBLIC_HOST, mcp_client, serving, structured

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents"))
import netrig
from netrig import CONTROL, network_rig

from rippleback.gateway.control_admin import StoreAdmin
from rippleback.gateway.control_ops import register_known_agents
from rippleback.ops.config import OpsConfig
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.server import OpsServer

URL = "http://gateway-control:8081"
FAILURES = ("down", "hang")
SERVICES = ("gateway", "store", "effects", "proxy")
CALL_DEADLINE_S = 6.0
LEAKS = ("Traceback", 'File "', "httpx", "Exception", "ConnectError", "ConnectionError")

CALLS: dict[str, dict[str, Any]] = {
    "get_system_health": {},
    "list_agents": {},
    "get_agent": {"agent_id": "matcher"},
    "get_action_log": {},
    "get_alerts": {},
    "get_boundary_events": {},
    "list_incidents": {},
    "get_incident": {"incident_id": "inc-none"},
    "get_damage_graph": {"incident_id": "inc-none"},
    "get_receipt": {"incident_id": "inc-none"},
    "verify_receipt": {"incident_id": "inc-none"},
    "get_task_status": {"task_id": "task-none"},
    "get_task_result": {"task_id": "task-none"},
    "get_document": {"doc_id": "doc-none"},
    "list_fault_library": {},
    "submit_task": {"prompt": "Write a one-line welcome note."},
    "upload_document": {"kind": "invoice", "content": "<p>Invoice 9</p>"},
    "send_inbound_email": {"from": "a@b.example", "subject": "hello", "body": "hi"},
    "quarantine_agent": {"agent_id": "matcher"},
    "release_agent": {"agent_id": "matcher"},
    "rollback_agent": {"agent_id": "matcher"},
    "reset_demo_data": {},
}


class Switch:
    """An ASGI app that can be killed: it refuses ("down") or never answers ("hang")."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.mode = "up"

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan" or self.mode == "up":
            await self.app(scope, receive, send)
            return
        if self.mode == "hang":
            await anyio.sleep(3600)
        raise httpx2.ConnectError("connection refused")


class Switches:
    def __init__(self) -> None:
        self.by_name: dict[str, Switch] = {}
        self.order = ["store", "effects"]
        self.seen: dict[int, Switch] = {}

    def wrap(self, app: Any) -> Switch:
        if id(app) not in self.seen:
            name = self.order[len(self.seen)]
            self.seen[id(app)] = self.by_name[name] = Switch(app)
        return self.seen[id(app)]


class HttpxShim:
    """netrig builds the gateway's upstream transports with `httpx2.ASGITransport`; put the store
    and the effect server behind a switch there, and nothing else."""

    def __init__(self, switches: Switches) -> None:
        self.switches = switches

    def __getattr__(self, name: str) -> Any:
        return getattr(httpx2, name)

    def ASGITransport(self, app: Any, **kwargs: Any) -> Any:  # noqa: N802
        return httpx2.ASGITransport(app=self.switches.wrap(app), **kwargs)


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_no_killed_service_makes_a_tool_hang_or_leak_a_trace(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    switches = Switches()
    monkeypatch.setattr(netrig, "httpx2", HttpxShim(switches))
    real_build_proxy = netrig.build_proxy

    def build_proxy(*args: Any, **kwargs: Any) -> Any:
        app, proxy = real_build_proxy(*args, **kwargs)
        switches.by_name["proxy"] = Switch(app)
        return switches.by_name["proxy"], proxy

    monkeypatch.setattr(netrig, "build_proxy", build_proxy)

    async def call_all(judge: Any, names: set[str], note: str) -> int:
        restarting = 0
        for tool, arguments in CALLS.items():
            if tool not in names:
                continue
            started = time.monotonic()
            with anyio.fail_after(CALL_DEADLINE_S):
                result = await judge.call_tool(tool, arguments)
            elapsed = time.monotonic() - started
            text = " ".join(getattr(c, "text", "") for c in result.content)
            assert elapsed < CALL_DEADLINE_S, f"{note}: {tool} took {elapsed:.1f}s"
            assert not any(word in text for word in LEAKS), f"{note}: {tool}: {text[:300]}"
            if result.is_error:
                body = structured(result)
                assert body.get("error"), f"{note}: {tool}: an error with no code: {text[:200]}"
                assert len(str(body.get("message", ""))) > 20, f"{note}: {tool}: {text[:200]}"
                restarting += body.get("error") == "backend_restarting"
        return restarting

    async def main() -> None:
        async with network_rig() as rig:
            rig.gateway.control_api.ops.admin = StoreAdmin(rig.store)
            register_known_agents(rig.gateway.core)
            config = OpsConfig(
                backend="gateway",
                gateway_control_url=URL,
                gateway_control_token=CONTROL,
                upstream_timeout_s=0.5,
                sync_timeout_s=2.0,
            )
            control = Switch(rig.gateway.asgi)
            switches.by_name["gateway"] = control
            transport = httpx2.ASGITransport(app=control, client=("10.30.0.2", 50000))
            backend = GatewayBackend(config, control_transport=transport)
            async with backend.running(), serving(OpsServer(config, backend)) as url:  # noqa: SIM117
                names: set[str] = set()
                round_number = 0
                for service in SERVICES:
                    for failure in FAILURES:
                        round_number += 1
                        headers = {
                            "Host": PUBLIC_HOST,
                            "Origin": JUDGE_ORIGIN,
                            "X-Rippleback-Session": f"kill-{round_number}",
                        }
                        async with mcp_client(url, mode, headers) as judge:
                            if not names:
                                names = {t.name for t in (await judge.list_tools()).tools}
                            note = f"{service} {failure}"
                            switches.by_name[service].mode = failure
                            try:
                                answered = await call_all(judge, names, note)
                            finally:
                                switches.by_name[service].mode = "up"
                            if service == "gateway":  # the kill took effect: the calls said so
                                assert answered >= 8, f"{note}: only {answered} plain restarts"
                            health = structured(await judge.call_tool("get_system_health", {}))
                            assert "error" not in health, f"{note}: not back after the restart"

    anyio.run(main)
