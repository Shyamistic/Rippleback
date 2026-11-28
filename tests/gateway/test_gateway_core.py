"""The gateway core end to end in process: events per call, decisions, failures, tasks."""

from __future__ import annotations

from typing import Any

import anyio
import pytest
from gateway_support import Recorder, Rig, rig

from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.policy import Decision, Signal, Strength
from rippleback.gateway.registry import EffectClass, ToolClass
from rippleback.gateway.tokens import AgentIdentity

V = "2026-07-28"


async def open_task(r: Rig, agent: str = "matcher-1", role: str = "matcher") -> AgentIdentity:
    grant = await r.core.start_task(agent, role)
    assert grant is not None
    return r.core.tokens.verify(grant.token, declared_agent=agent)


def structured(result: Any) -> dict[str, Any]:
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def test_read_call_writes_tool_call_read_tool_result_and_strips_metadata() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            result = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert not result.is_error
            assert result.meta is None or "rippleback" not in result.meta
            assert structured(result)["record"]["key"] == "invoice:INV-1"
            assert r.kinds() == ["task_start", "tool_call", "read", "tool_result"]
            call, read, done = r.events()[1:]
            assert call["payload"]["protocol_version"] == V
            assert call["payload"]["decision"] == "allow"
            assert call["payload"]["effect_class"] == "none"
            assert read["payload"]["versions"] == done["payload"]["derived_from"]
            assert {e["task_id"] for e in r.events()} == {me.task_id}
            assert r.store.calls[-1][2]["task_id"] == me.task_id
            r.assert_contract()

    anyio.run(run)


def test_write_call_records_base_read_then_write() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            got = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            record = structured(got)["record"]
            value = {**record["value"], "status": "matched"}
            args = {"key": "invoice:INV-1", "base_version": record["version"], "value": value}
            wrote = await r.core.call_tool(me, "store.write", args, protocol_version="2025-11-25")
            assert not wrote.is_error
            assert r.kinds(5) == ["tool_call", "read", "write", "tool_result"]
            call = r.events(5)[0]["payload"]
            assert call["protocol_version"] == "2025-11-25" and call["read_only"] is False
            r.assert_contract()

    anyio.run(run)


def test_message_send_and_claim_produce_msg_send_and_delivery_to_the_claimer() -> None:
    async def run() -> None:
        async with rig() as r:
            sender = await open_task(r, "orchestrator-1", "orchestrator")
            sent = await r.core.call_tool(
                sender, "msg.send", {"to": "matcher-1", "body": "match INV-1"}, protocol_version=V
            )
            message = structured(sent)["message_id"]
            receiver = await open_task(r)
            claim = await r.core.call_tool(
                receiver, "queue.claim", {"queue": "inbox.matcher-1"}, protocol_version=V
            )
            assert structured(claim)["item"] == message
            events = [e for e in r.events() if e["kind"] in ("msg_send", "msg_deliver", "read")]
            assert [e["kind"] for e in events] == ["msg_send", "read", "msg_deliver"]
            assert events[2]["payload"] == {
                "message": message,
                "to_task": f"task:{receiver.task_id}",
                "to_agent": "matcher-1",
            }
            assert events[2]["task_id"] == receiver.task_id
            r.assert_contract()

    anyio.run(run)


def test_unknown_tool_is_denied_and_logged() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            result = await r.core.call_tool(me, "db.drop", {}, protocol_version=V)
            assert structured(result)["error"] == "RB_NOT_FOUND"
            call, done = r.events()[1:]
            assert call["payload"]["decision"] == "deny"
            assert done["payload"]["status"] == "error"
            assert done["payload"]["error_code"] == "RB_NOT_FOUND"
            r.assert_contract()

    anyio.run(run)


def test_unclassified_third_party_tool_is_held_and_never_called() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            result = await r.core.call_tool(me, "web.post", {"body": "hi"}, protocol_version=V)
            assert structured(result)["error"] == "RB_UNCLASSIFIED_EFFECT"
            assert r.third.calls == []
            assert r.events()[1]["payload"]["decision"] == "hold"
            assert r.events()[1]["payload"]["effect_class"] == "irreversible"
            r.assert_contract()

    anyio.run(run)


def test_classified_third_party_call_is_a_document_read_plus_an_effect() -> None:
    async def run() -> None:
        async with rig() as r:
            r.core.registry.classify(
                "web.post", ToolClass(EffectClass.IRREVERSIBLE, read_only=False)
            )
            r.core.registry.classify("web.search", ToolClass(EffectClass.NONE, read_only=True))
            me = await open_task(r)
            posted = await r.core.call_tool(me, "web.post", {"body": "hi"}, protocol_version=V)
            assert not posted.is_error and "rippleback" not in (posted.meta or {})
            assert r.third.calls[-1][2] is None or "rippleback" not in r.third.calls[-1][2]
            kinds = r.kinds()
            assert kinds[1:] == [
                "tool_call",
                "read",
                "effect_submit",
                "effect_release",
                "tool_result",
            ]
            doc_ref = r.events()[2]["payload"]["documents"][0]
            assert doc_ref.removeprefix("document:") in r.documents.documents
            await r.core.call_tool(me, "web.search", {"q": "x"}, protocol_version=V)
            assert r.kinds(7) == ["tool_call", "read", "tool_result"]
            r.assert_contract()

    anyio.run(run)


def test_pre_deny_stops_the_call_before_the_tool_server() -> None:
    hook = Recorder()
    hook.pre_decision = Decision.deny("spend cap", Signal("caps", Strength.HARD))

    async def run() -> None:
        async with rig(hook) as r:
            me = await open_task(r)
            before = len(r.store.calls)
            result = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert structured(result) == {
                "error": "RB_DENIED",
                "message": "spend cap",
                "retryable": False,
            }
            assert len(r.store.calls) == before
            assert r.kinds()[1:] == ["tool_call", "tool_result"]

    anyio.run(run)


def test_fenced_read_fails_fast_records_no_read_and_names_the_fenced_members() -> None:
    hook = Recorder()
    members = ("version:v-1",)
    hook.post_decision = Decision.deny("fenced", code=ErrorCode.FENCED, derived_from=members)

    async def run() -> None:
        async with rig(hook) as r:
            me = await open_task(r)
            result = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            content = structured(result)
            assert content["error"] == "RB_FENCED" and content["retryable"] is True
            assert "derived_from" not in content
            assert r.kinds()[1:] == ["tool_call", "tool_result"]
            done = r.events()[2]["payload"]
            assert done["error_code"] == "RB_FENCED" and done["derived_from"] == list(members)
            _, seen = hook.post_views[-1]
            assert seen.derived_from and seen.events[0].kind == "read"
            r.assert_contract()

    anyio.run(run)


def test_quarantine_decision_suspends_the_agent() -> None:
    hook = Recorder()
    hook.pre_decision = Decision.quarantine("two signals")

    async def run() -> None:
        async with rig(hook) as r:
            me = await open_task(r)
            result = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert structured(result)["error"] == "RB_QUARANTINED"
            assert r.core.tokens.is_suspended("matcher-1")
            assert r.core.agent_state("matcher-1") == "quarantined"

    anyio.run(run)


def test_writes_hold_the_commit_lock_through_pre_and_reads_do_not() -> None:
    hook = Recorder()

    async def run() -> None:
        async with rig(hook) as r:
            me = await open_task(r)
            got = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            record = structured(got)["record"]
            args = {
                "key": "invoice:INV-1",
                "base_version": record["version"],
                "value": record["value"],
            }
            await r.core.call_tool(me, "store.write", args, protocol_version=V)
            assert hook.lock_held_in_pre == [False, True]

    anyio.run(run)


def test_inbound_rippleback_meta_is_dropped_with_a_soft_signal() -> None:
    hook = Recorder()

    async def run() -> None:
        async with rig(hook) as r:
            me = await open_task(r)
            meta = {"rippleback": {"reads": []}}
            await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V, request_meta=meta
            )
            assert [s.detector for s in hook.pre_views[-1].signals] == ["gateway.inbound"]
            assert "rippleback" not in (r.store.calls[-1][2].get("reads", {}) or {})

    anyio.run(run)


def test_calls_need_an_open_task_token() -> None:
    async def run() -> None:
        async with rig() as r:
            agent = r.core.issue_agent_token("matcher-1", "matcher").identity
            result = await r.core.call_tool(agent, "store.get", {"key": "k"}, protocol_version=V)
            assert structured(result)["error"] == "RB_DENIED"
            me = await open_task(r)
            await r.core.end_task(me, "ok")
            after = await r.core.call_tool(me, "store.get", {"key": "k"}, protocol_version=V)
            assert structured(after)["error"] == "RB_DENIED"
            assert r.kinds() == ["task_start", "task_end"]
            with pytest.raises(KeyError):
                await r.core.end_task(me, "ok")
            r.assert_contract()

    anyio.run(run)


def test_ledger_failure_fails_closed() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            r.ledger.fail_next = True
            first = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert structured(first)["error"] == "RB_UPSTREAM_UNAVAILABLE"
            calls = len(r.store.calls)
            second = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert structured(second)["error"] == "RB_UPSTREAM_UNAVAILABLE"
            assert len(r.store.calls) == calls
            assert r.core.health()["status"] == "ledger_unavailable"

    anyio.run(run)


def test_upstream_failure_is_recorded_as_an_error_result() -> None:
    async def run() -> None:
        async with rig() as r:
            me = await open_task(r)
            r.core.upstreams.get("store").stop()
            result = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert structured(result)["error"] == "RB_UPSTREAM_UNAVAILABLE"
            assert r.events()[-1]["payload"]["error_code"] == "RB_UPSTREAM_UNAVAILABLE"
            r.assert_contract()

    anyio.run(run)


def test_bypass_attempts_are_logged_and_rate_limited() -> None:
    async def run() -> None:
        async with rig() as r:
            for _ in range(25):
                await r.core.record_bypass(
                    source="10.0.0.9",
                    target="gateway-mcp",
                    protocol="mcp",
                    outcome="rejected_token",
                    detail="expired",
                )
            assert r.kinds().count("bypass_attempt") == 20
            r.assert_contract()

    anyio.run(run)


def test_sealed_intake_and_config_change_reach_task_start() -> None:
    async def run() -> None:
        async with rig() as r:
            submitted = r.core.submit_sealed_task("pay INV-1", sealed=True, idempotency_key="k1")
            again = r.core.submit_sealed_task("pay INV-1", sealed=True, idempotency_key="k1")
            assert again is submitted and submitted.status == "queued"
            r.core.issue_agent_token("orchestrator-1", "orchestrator")
            change = await r.core.change_config(
                "orchestrator-1",
                prompt="You route invoices.",
                tools=["msg.send"],
                model_id="scripted",
                temperature=0.0,
                changed_by="operator",
            )
            grant = await r.core.start_task("orchestrator-1", "orchestrator", intake=True)
            assert grant is not None and grant.prompt == "pay INV-1"
            assert grant.task_id == submitted.task_id
            assert grant.config_version == change.config_version
            start = r.events()[-1]
            assert start["kind"] == "task_start"
            assert start["payload"]["spec_hash"] == submitted.spec_hash
            assert submitted.status == "running"
            assert await r.core.start_task("orchestrator-1", "orchestrator", intake=True) is None
            identity = r.core.tokens.verify(grant.token, declared_agent="orchestrator-1")
            await r.core.end_task(identity, "ok")
            assert submitted.status == "done"
            assert "config_change" in r.kinds()
            r.assert_contract()

    anyio.run(run)
