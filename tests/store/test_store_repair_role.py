"""The repair role (D00-59), through the real GatewayCore and the real store, on both backends.

An agent task token calling `store.restore` or an as-of tool is refused with `RB_DENIED` and the
store never sees the call. The repair task, which has the role `repair`, succeeds.
"""

from __future__ import annotations

from typing import Any

import anyio
import pytest

from agents.runtime.client import GatewaySession
from rippleback.gateway.repair_role import REPAIR_ROLE, REPAIR_TOOLS
from rippleback.gateway.tokens import AgentIdentity
from rippleback.store import PostgresStore, StoreServer
from tests.store.gatewayharness import serve
from tests.store.storehelp import BACKENDS, new_store
from tests.store.test_store_gateway import Rig, body, open_task, store_rig

KEY = "invoice:INV-1"
REPAIR_AGENT = "rb-repair"


async def open_repair_task(r: Rig) -> AgentIdentity:
    grant = await r.core.start_task(REPAIR_AGENT, REPAIR_ROLE, epoch=1)
    assert grant is not None
    return r.core.tokens.verify(grant.token, declared_agent=REPAIR_AGENT)


async def two_versions(r: Rig, me: AgentIdentity) -> tuple[str, str]:
    """The seeded version of INV-1 and the version an agent writes over it."""
    got = await r.call(me, "store.get", key=KEY)
    first = body(got)["version"]
    wrote = await r.call(
        me, "store.write", key=KEY, base_version=first, value={**body(got)["record"], "status": "x"}
    )
    assert not wrote.is_error
    return first, body(wrote)["version"]


def repair_calls(first: str, second: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("store.restore", {"key": KEY, "base_version": second, "source_version": first}),
        ("store.get_many_as_of", {"versions": {KEY: first}}),
        ("store.query_as_of", {"table": "invoice", "predicate": {}, "versions": {KEY: first}}),
    ]


def test_the_repair_tools_are_exactly_the_ones_the_contract_names() -> None:
    assert {"store.restore", "store.get_many_as_of", "store.query_as_of"} == REPAIR_TOOLS


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_agent_task_token_is_refused_every_repair_tool_and_the_store_is_untouched(
    backend: str,
) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            first, second = await two_versions(r, me)
            for tool, arguments in repair_calls(first, second):
                before = len(r.ledger.events())
                result = await r.call(me, tool, **arguments)
                assert result.is_error, tool
                assert body(result)["error"] == "RB_DENIED", tool
                assert REPAIR_ROLE in body(result)["message"]
                # Logged as a denied call and nothing else: no read, no write.
                new = r.ledger.events()[before:]
                assert [e["kind"] for e in new] == ["tool_call", "tool_result"], tool
                assert new[0]["payload"]["decision"] == "deny"
                assert new[1]["payload"]["status"] == "error"
                assert new[1]["payload"]["error_code"] == "RB_DENIED"
            assert r.store.live_version(KEY) == second  # restore changed nothing

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_agent_cannot_claim_the_role_in_the_request_meta(backend: str) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            first, second = await two_versions(r, me)
            tool, arguments = repair_calls(first, second)[0]
            result = await r.core.call_tool(
                me,
                tool,
                arguments,
                protocol_version="2026-07-28",
                request_meta={"rippleback": {"role": REPAIR_ROLE}},
            )
            assert result.is_error and body(result)["error"] == "RB_DENIED"
            assert r.store.live_version(KEY) == second

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_repair_task_may_restore_and_read_as_of(backend: str) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            first, second = await two_versions(r, me)
            repair = await open_repair_task(r)

            as_of = await r.call(repair, "store.get_many_as_of", versions={KEY: first})
            assert not as_of.is_error
            assert body(as_of)["records"][0]["version"] == first
            query = await r.call(
                repair,
                "store.query_as_of",
                table="invoice",
                predicate={"op": "eq", "field": "status", "value": "received"},
                versions={KEY: first},
            )
            assert not query.is_error and [x["version"] for x in body(query)["records"]] == [first]

            restored = await r.call(
                repair, "store.restore", key=KEY, base_version=second, source_version=first
            )
            assert not restored.is_error and body(restored)["noop"] is False
            assert r.store.live_version(KEY) == body(restored)["version"]
            write = [e for e in r.ledger.events() if e["kind"] == "write"][-1]["payload"]
            assert write["restored_from"] == first and write["base_version"] == second
            # The agent task still reads the restored record through its own tools.
            got = await r.call(me, "store.get", key=KEY)
            assert body(got)["record"]["status"] == "received"

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_store_server_refuses_a_repair_tool_without_the_forwarded_repair_role(
    backend: str,
) -> None:
    """A call that skipped the gateway's policy chain fails closed at the store."""

    async def run() -> None:
        store = new_store(backend)
        try:
            first = store.create_with_key("invoice", KEY, {"invoice_number": "INV-1"})["version"]
            server = StoreServer(store)
            async with serve(server.app, "t") as connection, GatewaySession(connection) as session:
                inner = session._session
                assert inner is not None
                agent = {"rippleback": {"role": "matcher", "epoch": 0}}
                for meta in (None, agent, {"rippleback": {"role": "matcher"}}, {"other": 1}):
                    refused = await inner.call_tool(
                        "store.get_many_as_of", {"versions": {KEY: first}}, meta=meta
                    )
                    assert refused.is_error and refused.structured_content is not None
                    assert refused.structured_content["error"] == "RB_DENIED"
                allowed = await inner.call_tool(
                    "store.get_many_as_of",
                    {"versions": {KEY: first}},
                    meta={"rippleback": {"role": REPAIR_ROLE}},
                )
                assert not allowed.is_error
                redo = await inner.call_tool(
                    "store.get_many_as_of",
                    {"versions": {KEY: first}},
                    meta={"rippleback": {"role": "matcher", "epoch": 1}},
                )
                assert not redo.is_error  # a task of a repair epoch, run as the original agent
                get = await inner.call_tool("store.get", {"key": KEY})  # not a repair tool
                assert not get.is_error
        finally:
            if isinstance(store, PostgresStore):
                store.close()

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_redo_task_of_a_repair_epoch_reads_as_of_under_the_original_agents_role(
    backend: str,
) -> None:
    """Repair redoes a task as the original agent in the repair's epoch (repair/redo.py)."""

    async def run() -> None:
        async with store_rig(backend) as r:
            me = await open_task(r)
            first, second = await two_versions(r, me)
            grant = await r.core.start_task("matcher-1", "matcher", epoch=1, redo_of="task:x")
            assert grant is not None
            redo = r.core.tokens.verify(grant.token, declared_agent="matcher-1")
            as_of = await r.call(redo, "store.get_many_as_of", versions={KEY: first})
            assert not as_of.is_error and body(as_of)["records"][0]["version"] == first
            # The same agent's ordinary task, epoch 0, is still refused.
            again = await r.call(me, "store.get_many_as_of", versions={KEY: first})
            assert again.is_error and body(again)["error"] == "RB_DENIED"
            assert r.store.live_version(KEY) == second

    anyio.run(run)


@pytest.mark.parametrize("backend", BACKENDS)
def test_other_roles_are_refused_too_and_non_repair_tools_are_not_affected(backend: str) -> None:
    async def run() -> None:
        async with store_rig(backend) as r:
            grant = await r.core.start_task("auditor-1", "auditor")
            assert grant is not None
            auditor = r.core.tokens.verify(grant.token, declared_agent="auditor-1")
            first, second = await two_versions(r, auditor)
            tool, arguments = repair_calls(first, second)[1]
            denied = await r.call(auditor, tool, **arguments)
            assert denied.is_error and body(denied)["error"] == "RB_DENIED"
            allowed = await r.call(auditor, "store.get_many", keys=[KEY])
            assert not allowed.is_error

    anyio.run(run)
