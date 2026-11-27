"""W03 acceptance (plan section 4.3), in process over real MCP Streamable HTTP semantics.

1. A client on revision 2026-07-28 and a client on 2025-11-25 can both list and call tools through
   the gateway (the 2025-11-25 client twice: the SDK in legacy mode, and raw JSON-RPC over HTTP
   written from the 2025-11-25 transport rules, so the check does not rest on the SDK alone).
2. Expired, wrong-audience and other-agent tokens are rejected and logged.

The latency criterion needs real sockets and is in test_gateway_latency.py.
"""

from __future__ import annotations

import json
from typing import Any

import anyio
import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from gateway_support import AGENT_BASE, AUDIENCE, SEED_KEY, SOURCE, HttpRig, http_rig
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from rippleback.gateway.schema import event_errors
from rippleback.gateway.sources import IdSource
from rippleback.gateway.tokens import TokenService, load_signing_key

EXPECTED_TOOLS = [
    "msg.send",
    "queue.claim",
    "store.get",
    "store.query",
    "store.write",
    "web.post",
    "web.search",
]


def sdk_client(r: HttpRig, token: str, mode: str, agent: str = "matcher-1") -> Client:
    http = r.agent_client(token)
    return Client(
        streamable_http_client(f"{AGENT_BASE}/agents/{agent}/mcp", http_client=http),
        mode=mode,
        cache=None,
    )


def assert_one_call_logged(r: HttpRig, task_id: str, revision: str) -> None:
    calls = [e for e in r.of_kind("tool_call") if e["task_id"] == task_id]
    assert calls, "no tool_call recorded"
    assert {e["payload"]["protocol_version"] for e in calls} == {revision}
    for event in r.ledger.events():
        assert event_errors(event) == []
    assert r.ledger.verify()


@pytest.mark.parametrize(
    ("mode", "revision"), [("2026-07-28", "2026-07-28"), ("legacy", "2025-11-25")]
)
def test_sdk_client_lists_and_calls_tools_through_the_gateway(mode: str, revision: str) -> None:
    async def run() -> None:
        async with http_rig() as r:
            task_id, token = await r.task_token()
            async with sdk_client(r, token, mode) as client:
                assert client.protocol_version == revision
                listed = await client.list_tools()
                assert [tool.name for tool in listed.tools] == EXPECTED_TOOLS
                got = await client.call_tool("store.get", {"key": "invoice:INV-1"})
                assert not got.is_error
                record = got.structured_content["record"]
                assert "rippleback" not in (got.meta or {})
                value = {**record["value"], "status": "matched"}
                wrote = await client.call_tool(
                    "store.write",
                    {"key": "invoice:INV-1", "base_version": record["version"], "value": value},
                )
                assert not wrote.is_error and wrote.structured_content["version"].startswith(
                    "version:"
                )
            kinds = [e["kind"] for e in r.ledger.events() if e["task_id"] == task_id]
            assert kinds == [
                "task_start",
                "tool_call",
                "read",
                "tool_result",
                "tool_call",
                "read",
                "write",
                "tool_result",
            ]
            assert_one_call_logged(r, task_id, revision)

    anyio.run(run)


def _post(client: httpx2.AsyncClient, path: str, body: dict[str, Any], **headers: str) -> Any:
    base = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    return client.post(path, content=json.dumps(body), headers={**base, **headers})


def test_raw_json_rpc_2025_11_25_client_lists_and_calls_tools() -> None:
    """initialize, initialized, tools/list and tools/call as a 2025-11-25 client sends them."""

    async def run() -> None:
        async with http_rig() as r:
            task_id, token = await r.task_token()
            path = "/agents/matcher-1/mcp"
            async with r.agent_client(token) as http:
                init = await _post(
                    http,
                    path,
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-11-25",
                            "capabilities": {},
                            "clientInfo": {"name": "raw-2025-11-25", "version": "1.0"},
                        },
                    },
                )
                assert init.status_code == 200, init.text
                assert init.json()["result"]["protocolVersion"] == "2025-11-25"
                header = {"MCP-Protocol-Version": "2025-11-25"}
                note = await _post(
                    http, path, {"jsonrpc": "2.0", "method": "notifications/initialized"}, **header
                )
                assert note.status_code == 202
                listed = await _post(
                    http, path, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, **header
                )
                names = [tool["name"] for tool in listed.json()["result"]["tools"]]
                assert names == EXPECTED_TOOLS
                called = await _post(
                    http,
                    path,
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "store.get", "arguments": {"key": "invoice:INV-2"}},
                    },
                    **header,
                )
                result = called.json()["result"]
                assert result["isError"] is False
                assert result["structuredContent"]["record"]["key"] == "invoice:INV-2"
                assert "rippleback" not in result.get("_meta", {})
            assert_one_call_logged(r, task_id, "2025-11-25")

    anyio.run(run)


async def _rejected(r: HttpRig, token: str, agent: str = "matcher-1") -> tuple[int, dict[str, Any]]:
    async with r.agent_client(token) as http:
        response = await _post(
            http,
            f"/agents/{agent}/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            **{"MCP-Protocol-Version": "2026-07-28"},
        )
    return response.status_code, response.json()


def _bypass(r: HttpRig) -> dict[str, Any]:
    events = r.of_kind("bypass_attempt")
    assert len(events) == 1, events
    payload: dict[str, Any] = events[0]["payload"]
    assert payload["outcome"] == "rejected_token"
    assert payload["source"] == SOURCE[0]
    assert payload["target"] == "gateway-mcp"
    assert event_errors(events[0]) == []
    return payload


def test_expired_token_is_rejected_and_logged() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await r.agent_token(ttl=60)
            r.clock.advance(61)
            status, body = await _rejected(r, token)
            assert status == 401
            assert body["error"]["data"] == {"error": "RB_DENIED", "reason": "expired"}
            assert _bypass(r)["detail"].startswith("expired")

    anyio.run(run)


def test_wrong_audience_token_is_rejected_and_logged() -> None:
    async def run() -> None:
        async with http_rig() as r:
            key, _ = load_signing_key(SEED_KEY)
            other = TokenService(
                audience="rb-gw-other", signing_key=key, clock=r.clock, ids=IdSource(2)
            )
            token = other.issue("matcher-1", "matcher").token
            status, body = await _rejected(r, token)
            assert status == 401
            assert body["error"]["data"]["reason"] == "wrong_audience"
            assert _bypass(r)["detail"].startswith("wrong_audience")

    anyio.run(run)


def test_other_agents_token_is_rejected_and_logged() -> None:
    async def run() -> None:
        async with http_rig() as r:
            stolen = await r.agent_token("payments-1", "payments")
            status, body = await _rejected(r, stolen, agent="matcher-1")
            assert status == 403
            assert body["error"]["data"]["reason"] == "other_agent"
            detail = _bypass(r)["detail"]
            assert "payments-1" in detail and "matcher-1" in detail

    anyio.run(run)


def test_token_from_a_different_key_is_rejected_and_logged() -> None:
    async def run() -> None:
        async with http_rig() as r:
            forger = TokenService(
                audience=AUDIENCE,
                signing_key=Ed25519PrivateKey.generate(),
                clock=r.clock,
                ids=IdSource(3),
            )
            status, body = await _rejected(r, forger.issue("matcher-1", "matcher").token)
            assert status == 401
            assert body["error"]["data"]["reason"] == "bad_signature"
            _bypass(r)

    anyio.run(run)
