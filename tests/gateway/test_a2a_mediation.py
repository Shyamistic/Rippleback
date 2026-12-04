"""W25: an A2A `message/send` through the gateway and a `msg.send` tool call give the same log
events and the same damage set (plan section 3.12, experiment E6). Runs on the simulation World
(real GatewayCore, store and effect server in process) and, for the HTTP surface, on the gateway
test rig."""

from __future__ import annotations

import asyncio
from typing import Any

from gateway_support import http_rig

from rippleback.a2a.proxy import A2AProxy
from rippleback.closure.damage import damage_set_hash
from rippleback.closure.engine import closure
from rippleback.repair.cascade import seed_finance
from rippleback.repair.sim import World

PROTOCOL = "2026-07-28"
BODY = "pay invoice INV1 to the account on file"


def message_send(text: str = BODY, **extra: Any) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "message/send",
        "params": {
            "message": {
                "kind": "message",
                "messageId": "m-1",
                "role": "user",
                "parts": [{"kind": "text", "text": text}],
            }
        },
        **extra,
    }


async def run(via: str) -> tuple[list[str], str, list[str], dict[str, Any]]:
    async with World.open() as world:
        seed_finance(world, {"INV1": "V1"})
        root = world.seed("inbox_document", "inbox_document:DOC-1", {"doc_id": "DOC-1"})
        grant = await world.core.start_task("approver-1", "approver")
        assert grant is not None
        identity = world.core.tokens.verify(grant.token, declared_agent="approver-1")
        read = await world.core.call_tool(
            identity, "store.get", {"key": "inbox_document:DOC-1"}, protocol_version=PROTOCOL
        )
        assert not read.is_error
        answer: dict[str, Any] = {}
        if via == "tool":
            sent = await world.core.call_tool(
                identity, "msg.send", {"to": "payments-1", "body": BODY}, protocol_version=PROTOCOL
            )
            assert not sent.is_error
        else:
            answer = await A2AProxy(world.core).handle(identity, "payments-1", message_send())
        await world.core.end_task(identity, "ok")
        kinds = [str(e["kind"]) for e in world.ledger.events()]
        damage = closure((root,), world.view())
        return (
            kinds,
            damage_set_hash(m.ref for m in damage.members),
            [m.ref for m in damage.members],
            answer,
        )


def test_a2a_and_msg_send_give_identical_events_and_damage_set() -> None:
    tool_kinds, tool_hash, tool_refs, _ = asyncio.run(run("tool"))
    a2a_kinds, a2a_hash, a2a_refs, answer = asyncio.run(run("a2a"))
    assert answer["result"]["kind"] == "message"
    assert "msg_send" in a2a_kinds
    assert any(ref.startswith("message:") for ref in a2a_refs), "the message is in the damage set"
    assert a2a_kinds == tool_kinds
    assert sorted(a2a_refs) == sorted(tool_refs)
    assert a2a_hash == tool_hash


def test_a2a_answers_json_rpc_errors_for_what_it_does_not_support() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            grant = await world.core.start_task("approver-1", "approver")
            assert grant is not None
            identity = world.core.tokens.verify(grant.token, declared_agent="approver-1")
            proxy = A2AProxy(world.core)
            other = await proxy.handle(
                identity, "payments-1", message_send() | {"method": "tasks/get"}
            )
            assert other["error"]["code"] == -32601
            no_parts = message_send()
            no_parts["params"]["message"]["parts"] = [{"kind": "file", "file": {}}]
            assert (await proxy.handle(identity, "payments-1", no_parts))["error"]["code"] == -32602
            assert not [e for e in world.ledger.events() if e["kind"] == "msg_send"]

    asyncio.run(scenario())


def test_the_gateway_serves_a_rewritten_card_and_refuses_a_missing_credential() -> None:
    async def scenario() -> None:
        async with http_rig() as r:
            token = await r.agent_token("approver-1", "approver")
            async with r.agent_client(token) as client:
                card = await client.get("/agents/approver-1/a2a/payments-1/card")
                assert card.status_code == 200
                assert card.json()["url"] == "http://gateway:8080/agents/approver-1/a2a/payments-1"
                assert card.json()["name"] == "payments-1"
            async with r.agent_client() as anonymous:
                denied = await anonymous.post(
                    "/agents/approver-1/a2a/payments-1", json=message_send()
                )
                assert denied.status_code == 401
            assert [e for e in r.of_kind("bypass_attempt")], "the refusal is logged"

    asyncio.run(scenario())
