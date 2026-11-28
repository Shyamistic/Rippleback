"""Policy decisions, the combination rule and the result view."""

from __future__ import annotations

import anyio

from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.policy import (
    Action,
    AllowAll,
    CallView,
    Decision,
    PolicyChain,
    ResultView,
    Signal,
    Strength,
    TaskView,
    ToolEvent,
    combine,
)
from rippleback.gateway.registry import EffectClass, Risk

SOFT = Signal("scanner", Strength.SOFT, "hidden text", "document:" + "a" * 64)
HARD = Signal("canary", Strength.HARD)


def call_view() -> CallView:
    return CallView(
        call_id="call-1",
        agent_id="matcher-1",
        role="matcher",
        task_id="t-1",
        epoch=0,
        tool="store.get",
        arguments={"key": "invoice:INV-1"},
        args_hash="0" * 64,
        effect_class=EffectClass.NONE,
        read_only=True,
        risk=Risk.LOW,
        protocol_version="2026-07-28",
    )


def result_view() -> ResultView:
    return ResultView(
        is_error=False,
        error_code=None,
        events=(
            ToolEvent("read", {"primitive": "key_lookup", "versions": ["version:v_1"]}),
            ToolEvent("write", {"version": "version:v_2"}),
        ),
        derived_from=("version:v_1",),
        result={"content": []},
        result_hash="1" * 64,
    )


class Recorder:
    def __init__(self, pre: Decision, post: Decision) -> None:
        self.calls = 0
        self._pre, self._post = pre, post

    async def start(self, task: TaskView) -> Decision:
        self.calls += 1
        return self._pre

    async def pre(self, call: CallView) -> Decision:
        self.calls += 1
        return self._pre

    async def post(self, call: CallView, result: ResultView) -> Decision:
        self.calls += 1
        return self._post


def test_combine_carries_derived_from_of_every_refusal_only() -> None:
    combined = combine(
        [
            Decision(derived_from=("version:ignored",)),
            Decision.deny("fenced", code=ErrorCode.FENCED, derived_from=["version:a", "version:b"]),
            Decision.hold("held", derived_from=["version:b", "document:" + "c" * 64]),
        ]
    )
    assert combined.derived_from == ("version:a", "version:b", "document:" + "c" * 64)
    assert combine([Decision.allow()]).derived_from == ()


def test_combine_keeps_the_most_severe_decision_and_every_signal() -> None:
    decisions = [
        Decision.allow(SOFT),
        Decision.deny("fenced", HARD, code=ErrorCode.FENCED),
        Decision.hold("soft signal"),
        Decision.deny("later deny"),
    ]
    combined = combine(decisions)
    assert combined.action is Action.DENY
    assert combined.reason == "fenced"
    assert combined.error_code is ErrorCode.FENCED
    assert combined.signals == (SOFT, HARD)
    assert combine([Decision.hold("h"), Decision.quarantine("q")]).action is Action.QUARANTINE
    assert combine([]) == Decision()


def test_chain_runs_every_hook_even_after_a_denial() -> None:
    first = Recorder(Decision.deny("no"), Decision.allow())
    second = Recorder(Decision.allow(SOFT), Decision.quarantine("two signals", HARD))
    chain = PolicyChain([first, second])

    async def run() -> tuple[Decision, Decision]:
        return await chain.pre(call_view()), await chain.post(call_view(), result_view())

    pre, post = anyio.run(run)
    assert pre.action is Action.DENY and pre.signals == (SOFT,)
    assert post.action is Action.QUARANTINE and post.signals == (HARD,)
    assert first.calls == second.calls == 2


def test_allow_all_allows() -> None:
    async def run() -> tuple[Decision, Decision]:
        hook = AllowAll()
        return await hook.pre(call_view()), await hook.post(call_view(), result_view())

    assert anyio.run(run) == (Decision(), Decision())


def test_result_view_separates_outputs() -> None:
    view = result_view()
    assert [event.kind for event in view.outputs] == ["write"]


def test_signal_payload_has_the_alert_signal_shape() -> None:
    assert SOFT.to_payload() == {
        "detector": "scanner",
        "strength": "soft",
        "detail": "hidden text",
        "subject": "document:" + "a" * 64,
    }
    assert HARD.to_payload() == {"detector": "canary", "strength": "hard", "subject": None}
