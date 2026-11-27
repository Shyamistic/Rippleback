"""The agent listener: task endpoints, token refresh, and what it refuses."""

from __future__ import annotations

import anyio
from gateway_support import CONTROL_TOKEN, SOURCE, http_rig


def test_healthz_needs_no_token_and_says_nothing_else() -> None:
    async def run() -> None:
        async with http_rig() as r, r.agent_client() as http:
            response = await http.get("/healthz")
            assert response.status_code == 200 and response.json() == {"status": "ok"}

    anyio.run(run)


def test_control_paths_on_the_agent_listener_are_logged_and_not_served() -> None:
    async def run() -> None:
        async with http_rig() as r, r.agent_client(CONTROL_TOKEN) as http:
            response = await http.get("/control/v1/health")
            assert response.status_code == 404
            assert (await http.get("/nothing")).status_code == 404
            [event] = r.of_kind("bypass_attempt")
            assert event["payload"]["outcome"] == "denied"
            assert event["payload"]["target"] == "gateway-control"
            assert event["payload"]["source"] == SOURCE[0]

    anyio.run(run)


def test_missing_token_and_bad_origin_are_refused() -> None:
    async def run() -> None:
        async with http_rig() as r:
            async with r.agent_client() as http:
                response = await http.post("/agents/matcher-1/tasks", json={})
                assert response.status_code == 401
                assert response.headers["www-authenticate"].startswith("Bearer")
                assert response.json()["reason"] == "missing"
            token = await r.agent_token()
            async with r.agent_client(token, Origin="http://evil.example") as http:
                assert (await http.post("/agents/matcher-1/tasks", json={})).status_code == 403
            assert len(r.of_kind("bypass_attempt")) == 1

    anyio.run(run)


def test_task_lifecycle_through_the_agent_api() -> None:
    async def run() -> None:
        async with http_rig() as r:
            agent_token = await r.agent_token()
            async with r.agent_client(agent_token) as http:
                bad = await http.post("/agents/matcher-1/tasks", json={"parent_message": "m-1"})
                assert bad.status_code == 400 and bad.json()["error"] == "RB_INVALID"
                started = await http.post(
                    "/agents/matcher-1/tasks", json={"parent_message": "message:m-1"}
                )
                assert started.status_code == 201
                task = started.json()
            assert task["task"] == f"task:{task['task_id']}"
            start = r.of_kind("task_start")[-1]
            assert start["payload"]["parent_message"] == "message:m-1"
            async with r.agent_client(task["token"]) as http:
                nested = await http.post("/agents/matcher-1/tasks", json={})
                assert nested.status_code == 403
                wrong = await http.post("/agents/matcher-1/tasks/task-other/end", json={})
                assert wrong.status_code == 403
                refreshed = await http.post("/agents/matcher-1/token")
                assert refreshed.status_code == 200 and refreshed.json()["token"] != task["token"]
                done = await http.post(
                    f"/agents/matcher-1/tasks/{task['task_id']}/end", json={"status": "ok"}
                )
                assert done.status_code == 200
                again = await http.post(f"/agents/matcher-1/tasks/{task['task_id']}/end", json={})
                assert again.status_code == 409
                assert (await http.post("/agents/matcher-1/token")).status_code == 409
            assert r.of_kind("task_end")[-1]["payload"] == {
                "task": f"task:{task['task_id']}",
                "status": "ok",
            }

    anyio.run(run)


def test_mcp_route_only_takes_post() -> None:
    async def run() -> None:
        async with http_rig() as r:
            _, token = await r.task_token()
            async with r.agent_client(token) as http:
                for method in ("GET", "DELETE"):
                    response = await http.request(method, "/agents/matcher-1/mcp")
                    assert response.status_code == 405
                    assert response.headers["allow"] == "POST"

    anyio.run(run)


def test_quarantined_agent_is_refused_with_rb_quarantined() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await r.agent_token()
            r.gateway.core.quarantine("matcher-1")
            async with r.agent_client(token) as http:
                response = await http.post("/agents/matcher-1/tasks", json={})
            assert response.status_code == 403
            assert response.json()["error"] == "RB_QUARANTINED"

    anyio.run(run)


def test_an_agent_takes_a_sealed_task_from_the_intake() -> None:
    async def run() -> None:
        async with http_rig() as r:
            async with r.control_client() as control:
                submitted = await control.post(
                    "/control/v1/sealed-tasks", json={"prompt": "pay INV-1"}
                )
                assert submitted.status_code == 202
            token = await r.agent_token("orchestrator-1", "orchestrator")
            async with r.agent_client(token) as http:
                taken = await http.post("/agents/orchestrator-1/tasks", json={"intake": True})
                assert taken.status_code == 201
                assert taken.json()["prompt"] == "pay INV-1"
                assert taken.json()["task"] == submitted.json()["task_id"]
                empty = await http.post("/agents/orchestrator-1/tasks", json={"intake": True})
                assert empty.status_code == 200 and empty.json()["task_id"] is None

    anyio.run(run)
