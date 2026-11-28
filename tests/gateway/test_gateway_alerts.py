"""Alert payloads a policy hook returns become `alert` events in the call's group (W14)."""

from __future__ import annotations

import anyio
from gateway_support import Recorder, rig

from rippleback.gateway.policy import Action, Decision, Signal, Strength, combine

V = "2026-07-28"
SIGNAL = Signal("monitor.canary", Strength.HARD, "canary read", "version:v_1")


def alert(alert_id: str, action: str) -> dict[str, object]:
    return {
        "alert_id": alert_id,
        "incident_id": None,
        "signals": [SIGNAL.to_payload()],
        "action": action,
        "root_candidates": [{"ref": "version:v_1", "score": 1.0, "basis": "canary"}],
    }


def test_combine_keeps_every_alert_in_order() -> None:
    first = Decision(alerts=(alert("a-1", "none"),))
    second = Decision.hold("held")
    third = Decision(alerts=(alert("a-2", "hold"),))
    assert [a["alert_id"] for a in combine([first, second, third]).alerts] == ["a-1", "a-2"]


def test_alerts_are_appended_after_the_tool_result_with_the_task() -> None:
    async def run() -> None:
        recorder = Recorder()
        recorder.post_decision = Decision(alerts=(alert("a-1", "none"),))
        async with rig(recorder) as r:
            grant = await r.core.start_task("matcher-1", "matcher")
            assert grant is not None
            me = r.core.tokens.verify(grant.token, declared_agent="matcher-1")
            await r.core.call_tool(me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V)
            assert r.kinds() == ["task_start", "tool_call", "read", "tool_result", "alert"]
            event = r.events()[-1]
            assert event["task_id"] == me.task_id and event["agent_id"] == "matcher-1"
            assert event["payload"]["alert_id"] == "a-1"
            assert recorder.pre_views[0].config_version == grant.config_version
            r.assert_contract()

    anyio.run(run)


def test_a_refused_call_records_its_alert() -> None:
    async def run() -> None:
        recorder = Recorder()
        recorder.pre_decision = Decision(
            Action.QUARANTINE,
            "canary",
            (SIGNAL,),
            alerts=(alert("a-9", "quarantine"),),
        )
        async with rig(recorder) as r:
            grant = await r.core.start_task("matcher-1", "matcher")
            assert grant is not None
            me = r.core.tokens.verify(grant.token, declared_agent="matcher-1")
            result = await r.core.call_tool(
                me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
            )
            assert result.is_error
            assert r.kinds() == ["task_start", "tool_call", "tool_result", "alert"]
            assert r.events()[1]["payload"]["decision"] == "quarantine"
            r.assert_contract()

    anyio.run(run)
