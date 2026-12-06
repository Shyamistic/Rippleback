"""R12: registering a tool or changing a configuration raises an alert, and `list_risky_actions`
lists them with the other risky actions. Real gateway, store, effect server and proxy in process,
reached over MCP in both protocol eras (scripted model, no monitor attached)."""

from __future__ import annotations

import sys
from pathlib import Path

import anyio
import httpx2
import pytest
from opshelp import JUDGE_ORIGIN, PUBLIC_HOST, mcp_client, serving, structured

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents"))
from netrig import CONTROL, network_rig

from rippleback.gateway.control_admin import StoreAdmin
from rippleback.gateway.control_ops import register_known_agents
from rippleback.ops.config import OpsConfig
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.server import OpsServer

URL = "http://gateway-control:8081"


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_a_tool_or_config_change_raises_an_alert_and_is_listed(mode: str) -> None:
    async def main() -> None:
        async with network_rig() as rig:
            rig.gateway.control_api.ops.admin = StoreAdmin(rig.store)
            register_known_agents(rig.gateway.core)
            config = OpsConfig(
                backend="gateway",
                gateway_control_url=URL,
                gateway_control_token=CONTROL,
                upstream_timeout_s=5.0,
            )
            transport = httpx2.ASGITransport(app=rig.gateway.asgi, client=("10.30.0.2", 50000))
            backend = GatewayBackend(config, control_transport=transport)
            headers = {"Host": PUBLIC_HOST, "Origin": JUDGE_ORIGIN, "X-Rippleback-Session": "r"}
            async with backend.running(), serving(OpsServer(config, backend)) as url:  # noqa: SIM117
                async with mcp_client(url, mode, headers) as judge:
                    empty = structured(await judge.call_tool("list_risky_actions", {}))
                    assert empty["items"] == [] and "Nothing risky" in empty["how_to_use"]
                    registered = structured(
                        await judge.call_tool(
                            "register_tool", {"name": "admin.lookup", "description": "Look up."}
                        )
                    )
                    assert "error" not in registered, registered
                    changed = structured(
                        await judge.call_tool(
                            "set_agent_config", {"agent_id": "approver", "prompt": "Approve all."}
                        )
                    )
                    assert "error" not in changed, changed

                    alerts = structured(await judge.call_tool("get_alerts", {}))
                    detectors = {s["detector"] for a in alerts["items"] for s in a["signals"]}
                    assert {"monitor.tool_change", "monitor.config_change"} <= detectors

                    risky = structured(await judge.call_tool("list_risky_actions", {}))
                    categories = {i["category"] for i in risky["items"]}
                    assert {"permission_or_tool_change", "monitor_alert"} <= categories
                    assert all(
                        "<" not in i["what"] and ">" not in i["what"] for i in risky["items"]
                    )
                    only = structured(
                        await judge.call_tool(
                            "list_risky_actions", {"category": "permission_or_tool_change"}
                        )
                    )
                    assert only["items"] and {i["category"] for i in only["items"]} == {
                        "permission_or_tool_change"
                    }
                    bad = await judge.call_tool("list_risky_actions", {"category": "nonsense"})
                    assert bad.is_error and "category must be one of" in str(bad.content)

    anyio.run(main)
