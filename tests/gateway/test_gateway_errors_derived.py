"""Revision 2: an error tool_result is an input, and its derived_from names what decided it
(contracts/tools.md section 3, decision D00-43)."""

from __future__ import annotations

from typing import Any

import anyio
from gateway_support import Recorder, Rig, rig

from rippleback.gateway.policy import Decision
from rippleback.gateway.tokens import AgentIdentity

V = "2026-07-28"


async def open_task(r: Rig) -> AgentIdentity:
    grant = await r.core.start_task("matcher-1", "matcher")
    assert grant is not None
    return r.core.tokens.verify(grant.token, declared_agent="matcher-1")


def structured(result: Any) -> dict[str, Any]:
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def test_a_pre_refusal_records_what_the_policy_read() -> None:
    hook = Recorder()
    hook.pre_decision = Decision.deny("invariant", derived_from=["version:v-9"])

    async def run() -> None:
        async with rig(hook) as r:
            me = await open_task(r)
            await r.core.call_tool(me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V)
            assert r.events()[-1]["payload"]["derived_from"] == ["version:v-9"]
            r.assert_contract()

    anyio.run(run)


def test_a_conflict_derives_from_the_live_version() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            got = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            live = structured(got)["record"]["version"]
            stale = {"key": "invoice:INV-1", "base_version": "version:v-old", "value": {}}
            conflict = await r.core.call_tool(me, "store.write", stale, protocol_version=V)
            assert structured(conflict)["error"] == "RB_CONFLICT"
            call, read, done = r.events()[-3:]
            assert call["kind"] == "tool_call" and read["kind"] == "read"
            assert read["payload"]["versions"] == [live]
            assert done["payload"]["error_code"] == "RB_CONFLICT"
            assert done["payload"]["derived_from"] == [live]
            r.assert_contract()

    anyio.run(run)


def test_a_missing_key_is_read_with_its_key_and_derives_from_nothing() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            missing = await r.core.call_tool(
                me, "store.get", {"key": "invoice:NONE"}, protocol_version=V
            )
            assert structured(missing)["error"] == "RB_NOT_FOUND"
            read, done = r.events()[-2:]
            assert read["payload"] == {
                "primitive": "key_lookup",
                "versions": [],
                "record_keys": ["invoice:NONE"],
            }
            assert done["payload"]["derived_from"] == []
            r.assert_contract()

    anyio.run(run)
