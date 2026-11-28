"""The ladder's rules on their own: what each rung holds, and that every operation is idempotent."""

from __future__ import annotations

from rippleback.contain.ladder import Capability, Hold, Ladder


def held(ladder: Ladder, **overrides: object) -> str | None:
    call: dict[str, object] = {
        "task_id": "t1",
        "agent_id": "a1",
        "tool": "bank.payout",
        "effect_class": "irreversible",
        "read_only": False,
    }
    call.update(overrides)
    return ladder.held_reason(**call)  # type: ignore[arg-type]


def test_an_idle_ladder_holds_nothing() -> None:
    ladder = Ladder()
    assert ladder.idle and held(ladder) is None
    assert not ladder.effect_held(kind="bank.payout", effect_class="irreversible", agent_id="a1")


def test_a_hold_covers_one_task_and_optionally_one_tool() -> None:
    ladder = Ladder()
    assert ladder.hold(Hold("t1", "bank.payout")) and not ladder.hold(Hold("t1", "bank.payout"))
    assert held(ladder) is not None
    assert held(ladder, tool="msg.send") is None
    assert held(ladder, task_id="t2") is None
    assert ladder.hold(Hold("t2"))
    assert held(ladder, task_id="t2", tool="store.get", read_only=True) is not None
    assert ladder.unhold(Hold("t1", "bank.payout")) and not ladder.unhold(Hold("t1", "bank.payout"))
    assert held(ladder) is None


def test_a_capability_freeze_by_tool_class_or_agent() -> None:
    ladder = Ladder()
    assert ladder.freeze(Capability(effect_class="irreversible"))
    assert not ladder.freeze(Capability(effect_class="irreversible"))
    assert held(ladder) is not None and held(ladder, agent_id="b9") is not None
    assert held(ladder, effect_class="reversible", tool="store.write") is None
    assert held(ladder, effect_class="none", tool="store.get", read_only=True) is None
    assert ladder.effect_held(kind="mail.send", effect_class="irreversible", agent_id=None)
    ladder.unfreeze(Capability(effect_class="irreversible"))
    assert ladder.freeze(Capability(agent_id="a1"))
    assert ladder.agent_frozen("a1") and not ladder.agent_frozen("b1")
    assert held(ladder, tool="store.write", effect_class="reversible") is not None
    assert held(ladder, tool="store.get", effect_class="none", read_only=True) is None
    assert held(ladder, agent_id="b1") is None
    assert ladder.freeze(Capability(tool="doc.get"))
    assert held(ladder, agent_id="b1", tool="doc.get", read_only=True) is not None


def test_a_safe_point_halt_holds_every_call_and_every_effect() -> None:
    ladder = Ladder()
    assert ladder.halt() and not ladder.halt()
    assert held(ladder, tool="store.get", read_only=True) is not None
    assert ladder.effect_held(kind="report.publish", effect_class="compensable", agent_id=None)
    assert ladder.resume() and not ladder.resume() and ladder.idle


def test_describe_lists_every_engaged_rung() -> None:
    ladder = Ladder()
    ladder.hold(Hold("t1"))
    ladder.freeze(Capability(tool="bank.payout"))
    ladder.halt()
    assert ladder.describe() == {
        "halted": True,
        "holds": [{"task": "task:t1", "tool": None}],
        "frozen_capabilities": [{"tool": "bank.payout", "effect_class": None, "agent_id": None}],
    }
