"""R7a: implicit-task mode (contracts/tools.md section 1.1, D00-63), in process through the real
GatewayCore over MCP Streamable HTTP.

A client that holds only an agent credential issued with `implicit: true` never calls the control
API or the task endpoints. Its `tools/list` and `tools/call` are in the ledger under one implicit
task, with capture and the policy chain applied as for an explicit task.
"""

from __future__ import annotations

from typing import Any

import anyio
import pytest
from gateway_support import AGENT_BASE, Recorder, http_rig, rig
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.policy import Decision


async def implicit_token(r: Any, agent: str = "app-1", ttl: int = 900) -> str:
    async with r.control_client() as control:
        response = await control.post(
            "/control/v1/tokens",
            json={"agent_id": agent, "role": "external_app", "ttl_seconds": ttl, "implicit": True},
        )
    assert response.status_code == 201 and response.json()["implicit"] is True, response.text
    return str(response.json()["token"])


def sdk(r: Any, token: str, agent: str = "app-1") -> Client:
    http = r.agent_client(token)
    url = f"{AGENT_BASE}/agents/{agent}/mcp"
    return Client(streamable_http_client(url, http_client=http), mode="2026-07-28", cache=None)


def test_an_implicit_session_is_logged_under_one_implicit_task() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await implicit_token(r)
            async with sdk(r, token) as client:
                listed = await client.list_tools()
                assert "store.get" in [tool.name for tool in listed.tools]
                got = await client.call_tool("store.get", {"key": "invoice:INV-1"})
                assert not got.is_error
                again = await client.call_tool("store.get", {"key": "invoice:INV-1"})
                assert not again.is_error
            starts = r.of_kind("task_start")
            assert len(starts) == 1
            assert starts[0]["payload"]["mode"] == "implicit"
            task_id, agent = starts[0]["task_id"], starts[0]["agent_id"]
            assert agent == "app-1"
            calls = r.of_kind("tool_call")
            assert [c["payload"]["tool"] for c in calls] == ["tools/list", "store.get", "store.get"]
            assert {c["task_id"] for c in calls} == {task_id}
            results = r.of_kind("tool_result")
            assert [e["payload"]["status"] for e in results] == ["ok", "ok", "ok"]
            reads = r.of_kind("read")
            assert len(reads) == 2 and all(e["task_id"] == task_id for e in reads)
            assert all(e["payload"]["versions"] for e in reads)
            assert r.gateway.core.tasks.counts() == {"open": 1, "total": 1}
            r.clock.advance(121)
            assert await r.gateway.core.implicit.sweep() == [task_id]
            [end] = r.of_kind("task_end")
            assert end["task_id"] == task_id and end["payload"]["status"] == "ok"
            assert "idle" in end["payload"]["detail"]
            for event in r.ledger.events():
                from rippleback.gateway.schema import event_errors

                assert event_errors(event) == [], event
            assert r.ledger.verify()

    anyio.run(run)


def test_a_later_call_after_an_idle_end_opens_a_new_task() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await implicit_token(r)
            async with sdk(r, token) as client:
                await client.call_tool("store.get", {"key": "invoice:INV-1"})
                r.clock.advance(200)
                await client.call_tool("store.get", {"key": "invoice:INV-1"})
            starts = r.of_kind("task_start")
            assert len(starts) == 2 and starts[0]["task_id"] != starts[1]["task_id"]
            assert [e["task_id"] for e in r.of_kind("task_end")] == [starts[0]["task_id"]]

    anyio.run(run)


def test_a_session_ends_when_its_token_expires() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await implicit_token(r, ttl=60)
            async with sdk(r, token) as client:
                await client.call_tool("store.get", {"key": "invoice:INV-1"})
            r.clock.advance(61)
            ended = await r.gateway.core.implicit.sweep()
            assert len(ended) == 1
            assert "token expired" in r.of_kind("task_end")[0]["payload"]["detail"]

    anyio.run(run)


def test_a_client_without_a_valid_agent_credential_is_refused() -> None:
    async def run() -> None:
        async with http_rig() as r:
            good = await implicit_token(r)
            other = await implicit_token(r, agent="app-2")
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            headers = {"MCP-Protocol-Version": "2026-07-28", "Accept": "application/json"}
            async with r.agent_client() as http:
                none = await http.post("/agents/app-1/mcp", json=body, headers=headers)
            assert none.status_code == 401
            async with r.agent_client("not-a-token") as http:
                bad = await http.post("/agents/app-1/mcp", json=body, headers=headers)
            assert bad.status_code == 401
            async with r.agent_client(other) as http:
                crossed = await http.post("/agents/app-1/mcp", json=body, headers=headers)
            assert crossed.status_code == 403
            # a token in the URL is not read
            async with r.agent_client() as http:
                url = await http.post(f"/agents/app-1/mcp?token={good}", json=body, headers=headers)
            assert url.status_code == 401
            assert r.of_kind("task_start") == []
            assert len(r.of_kind("bypass_attempt")) >= 3

    anyio.run(run)


def test_an_ordinary_agent_token_still_needs_a_task() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await r.agent_token("matcher-1", "matcher")
            async with sdk(r, token, "matcher-1") as client:
                result = await client.call_tool("store.get", {"key": "invoice:INV-1"})
            assert result.is_error
            assert result.structured_content["error"] == ErrorCode.DENIED.value
            assert r.of_kind("task_start") == []

    anyio.run(run)


def test_an_implicit_credential_cannot_start_a_task() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await implicit_token(r)
            async with r.agent_client(token) as http:
                response = await http.post("/agents/app-1/tasks", json={})
            assert response.status_code == 403
            assert r.of_kind("task_start") == []

    anyio.run(run)


def test_the_policy_chain_sees_the_implicit_task_start_and_calls() -> None:
    hook = Recorder()

    async def run() -> None:
        async with rig(hook) as r:
            issued = r.core.issue_agent_token("app-1", "external_app", implicit=True)
            identity = r.core.tokens.verify(issued.token, declared_agent="app-1")
            assert identity.implicit and identity.task_id is None
            result = await r.core.call_tool(
                identity, "store.get", {"key": "invoice:INV-1"}, protocol_version="2026-07-28"
            )
            assert not result.is_error
            [view] = hook.start_views
            assert view.agent_id == "app-1" and view.epoch == 0
            [pre] = hook.pre_views
            assert pre.task_id == view.task_id and pre.tool == "store.get"
            assert len(hook.post_views) == 1
            assert r.core.tasks.get(view.task_id) is not None
            r.assert_contract()

    anyio.run(run)


def test_a_refused_implicit_start_answers_with_the_code_and_opens_nothing() -> None:
    hook = Recorder()
    hook.start_decision = Decision.deny(
        "config is tainted", code=ErrorCode.FENCED, derived_from=["config:cfg-1"]
    )

    async def run() -> None:
        async with rig(hook) as r:
            issued = r.core.issue_agent_token("app-1", "external_app", implicit=True)
            identity = r.core.tokens.verify(issued.token, declared_agent="app-1")
            result = await r.core.call_tool(
                identity, "store.get", {"key": "invoice:INV-1"}, protocol_version="2026-07-28"
            )
            assert result.is_error
            assert result.structured_content["error"] == ErrorCode.FENCED.value
            assert r.kinds() == []
            hook.start_decision = Decision()
            ok = await r.core.call_tool(
                identity, "store.get", {"key": "invoice:INV-1"}, protocol_version="2026-07-28"
            )
            assert not ok.is_error and r.kinds()[0] == "task_start"

    anyio.run(run)


def test_a_task_scoped_token_cannot_carry_the_implicit_claim() -> None:
    async def run() -> None:
        async with rig() as r:
            with pytest.raises(ValueError):
                r.core.tokens.issue("app-1", "external_app", task_id="task-1", implicit=True)

    anyio.run(run)
