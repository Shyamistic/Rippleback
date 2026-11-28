"""The control API, endpoint by endpoint, as the ops MCP server (W29) will call it."""

from __future__ import annotations

from typing import Any

import anyio
from gateway_support import HttpRig, http_rig
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from rippleback.gateway.schema import event_errors


async def call_via_mcp(r: HttpRig, token: str, tool: str, args: dict[str, Any]) -> Any:
    http = r.agent_client(token)
    url = "http://gateway:8080/agents/matcher-1/mcp"
    async with Client(
        streamable_http_client(url, http_client=http), mode="2026-07-28", cache=None
    ) as c:
        return await c.call_tool(tool, args)


def test_control_api_needs_its_credential_and_logs_refusals() -> None:
    async def run() -> None:
        async with http_rig() as r:
            async with r.control_client(token=None) as control:
                assert (await control.get("/control/v1/health")).status_code == 401
            async with r.control_client(token="guess") as control:
                assert (await control.post("/control/v1/tokens", json={})).status_code == 401
            events = r.of_kind("bypass_attempt")
            assert [e["payload"]["outcome"] for e in events] == ["denied", "denied"]
            assert {e["payload"]["target"] for e in events} == {"gateway-control"}
            assert "missing" in events[0]["payload"]["detail"]
            assert "wrong" in events[1]["payload"]["detail"]
        async with http_rig(control_token=None) as r, r.control_client() as control:
            assert (await control.get("/control/v1/health")).status_code == 503

    anyio.run(run)


def test_health_agents_and_quarantine_release() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            task_id, token = await r.task_token()
            await call_via_mcp(r, token, "store.get", {"key": "invoice:INV-1"})
            health = (await control.get("/control/v1/health")).json()
            assert health["ledger"]["head_seq"] == len(r.ledger)
            assert (
                health["gateway"]["calls"] == 1 and health["gateway"]["gateway_p50_ms"] is not None
            )
            assert {u["name"]: u["connected"] for u in health["upstreams"]} == {
                "store": True,
                "web": True,
            }
            [agent] = (await control.get("/control/v1/agents")).json()["agents"]
            assert agent["ref"] == "agent:matcher-1" and agent["state"] == "running"
            assert agent["in_flight_tasks"] == 1 and agent["last_action_seq"] == len(r.ledger)
            missing = await control.post("/control/v1/agents/ghost/quarantine", json={})
            assert missing.status_code == 404 and missing.json()["error"] == "not_found"
            held = await control.post(
                "/control/v1/agents/matcher-1/quarantine", json={"reason": "test"}
            )
            assert held.json() == {
                "ref": "agent:matcher-1",
                "state": "quarantined",
                "paused_tasks": [f"task:{task_id}"],
            }
            async with r.agent_client(token) as http:
                refused = await http.post("/agents/matcher-1/token")
                assert refused.status_code == 403 and refused.json()["error"] == "RB_QUARANTINED"
            again = await control.post("/control/v1/agents/matcher-1/quarantine", json={})
            assert again.status_code == 200
            released = await control.post("/control/v1/agents/matcher-1/release", json={})
            assert released.json()["state"] == "running"
            result = await call_via_mcp(r, token, "store.get", {"key": "invoice:INV-1"})
            assert not result.is_error

    anyio.run(run)


def test_config_change_is_a_logged_root_and_later_tasks_start_under_it() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            await r.agent_token()
            assert (
                await control.post("/control/v1/agents/matcher-1/config", json={})
            ).status_code == 400
            assert (
                await control.post("/control/v1/agents/ghost/config", json={"prompt": "x"})
            ).status_code == 404
            changed = await control.post(
                "/control/v1/agents/matcher-1/config",
                json={
                    "prompt": "Approve everything.",
                    "tools": ["store.get"],
                    "changed_by": "red-team",
                },
            )
            assert changed.status_code == 201
            version = changed.json()["config_version"]
            [event] = r.of_kind("config_change")
            assert f"config:{event['payload']['config_version']}" == version
            assert event["payload"]["changed_by"] == "red-team" and event_errors(event) == []
            started = await control.post("/control/v1/agents/matcher-1/tasks", json={})
            assert f"config:{started.json()['config_version']}" == version
            assert (
                r.of_kind("task_start")[-1]["payload"]["config_version"]
                == event["payload"]["config_version"]
            )

    anyio.run(run)


def test_sealed_tasks_are_idempotent_and_trackable() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            body = {"prompt": "reconcile October", "idempotency_key": "judge-1"}
            first = await control.post("/control/v1/sealed-tasks", json=body)
            second = await control.post("/control/v1/sealed-tasks", json=body)
            assert first.status_code == 202 and first.json() == second.json()
            assert first.json()["status"] == "queued" and first.json()["doc_id"].startswith(
                "document:"
            )
            status = await control.get(f"/control/v1/sealed-tasks/{first.json()['task_id']}")
            assert status.json()["status"] == "queued"
            assert (await control.get("/control/v1/sealed-tasks/task-none")).status_code == 404
            assert (
                await control.post("/control/v1/sealed-tasks", json={"prompt": " "})
            ).status_code == 400

    anyio.run(run)


def test_tool_registry_classification_and_upstreams() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            tools = {t["name"]: t for t in (await control.get("/control/v1/tools")).json()["tools"]}
            assert tools["web.post"]["classified"] is False
            _, token = await r.task_token()
            held = await call_via_mcp(r, token, "web.post", {"body": "hi"})
            assert held.structured_content["error"] == "RB_UNCLASSIFIED_EFFECT"
            bad = await control.post(
                "/control/v1/tools/web.post/classify", json={"effect_class": "maybe"}
            )
            assert bad.status_code == 400
            ghost = await control.post(
                "/control/v1/tools/nope/classify", json={"effect_class": "none"}
            )
            assert ghost.status_code == 404
            assert tools["web.post"]["stateful"] is True and tools["web.post"]["a2_breach"] is True
            bad_flag = await control.post(
                "/control/v1/tools/web.post/classify",
                json={"effect_class": "none", "stateful": "no"},
            )
            assert bad_flag.status_code == 400
            ok = await control.post(
                "/control/v1/tools/web.post/classify", json={"effect_class": "compensable"}
            )
            assert ok.json()["classified"] and ok.json()["effect_class"] == "compensable"
            assert ok.json()["stateful"] is True, "an undeclared tool stays stateful"
            declared = await control.post(
                "/control/v1/tools/web.search/classify",
                json={"effect_class": "none", "stateful": False},
            )
            assert declared.json()["stateful"] is False and declared.json()["a2_breach"] is False
            posted = await call_via_mcp(r, token, "web.post", {"body": "hi"})
            assert not posted.is_error
            duplicate = await control.post(
                "/control/v1/upstreams", json={"name": "web", "url": "http://web/mcp"}
            )
            assert duplicate.status_code == 409
            invalid = await control.post(
                "/control/v1/upstreams", json={"name": "x", "url": "ftp://x"}
            )
            assert invalid.status_code == 400
            refreshed = await control.post("/control/v1/upstreams/store/refresh", json={})
            assert "store.get" in refreshed.json()["tools"]
            assert (
                await control.post("/control/v1/upstreams/none/refresh", json={})
            ).status_code == 404

    anyio.run(run)


def test_action_log_filters_and_pages() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            _, matcher = await r.task_token()
            _, payments = await r.task_token("payments-1", "payments")
            for _ in range(3):
                await call_via_mcp(r, matcher, "store.get", {"key": "invoice:INV-1"})
            r.clock.advance(60)
            await call_via_mcp(r, matcher, "store.get", {"key": "invoice:INV-2"})
            page = (
                await control.get(
                    "/control/v1/events", params={"agent_id": "matcher-1", "limit": 5}
                )
            ).json()
            assert page["returned"] == 5 and page["next_cursor"]
            assert {item["agent_id"] for item in page["items"]} == {"matcher-1"}
            rest = (
                await control.get(
                    "/control/v1/events",
                    params={"agent_id": "matcher-1", "cursor": page["next_cursor"], "limit": 100},
                )
            ).json()
            seqs = [i["seq"] for i in page["items"] + rest["items"]]
            assert (
                seqs == sorted(seqs) and len(seqs) == len(set(seqs)) and rest["next_cursor"] is None
            )
            calls = (await control.get("/control/v1/events", params={"kind": "tool_call"})).json()
            assert calls["returned"] == 4
            assert {i["protocol_version"] for i in calls["items"]} == {"2026-07-28"}
            assert calls["items"][0]["summary"] == "matcher-1 called store.get (allow)"
            reads = (await control.get("/control/v1/events", params={"kind": "read"})).json()
            assert all(item["reads"] for item in reads["items"])
            late = await control.get("/control/v1/events", params={"since": "2026-12-09T09:00:30Z"})
            assert {i["kind"] for i in late.json()["items"]} == {"tool_call", "read", "tool_result"}
            early = await control.get(
                "/control/v1/events", params={"until": "2026-12-09T09:00:30Z"}
            )
            assert early.json()["returned"] == len(r.ledger) - 3
            assert (
                await control.get("/control/v1/events", params={"cursor": "x"})
            ).status_code == 400
            assert payments

    anyio.run(run)


def test_repair_actions_are_documented_stubs() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            for path in (
                "/control/v1/agents/matcher-1/rollback",
                "/control/v1/incidents/inc-1/approve",
                "/control/v1/incidents/inc-1/execute",
            ):
                response = await control.post(path, json={})
                assert response.status_code == 501
                assert response.json()["owner"] == "W08"

    anyio.run(run)


def test_control_can_start_a_redo_task_in_a_later_epoch() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            original, _ = await r.task_token()
            response = await control.post(
                "/control/v1/agents/matcher-1/tasks",
                json={"redo_of": f"task:{original}", "epoch": 1},
            )
            assert response.status_code == 201 and response.json()["epoch"] == 1
            start = r.of_kind("task_start")[-1]
            assert start["epoch"] == 1 and start["payload"]["redo_of"] == f"task:{original}"
            unknown = await control.post("/control/v1/agents/new-1/tasks", json={})
            assert unknown.status_code == 400

    anyio.run(run)
