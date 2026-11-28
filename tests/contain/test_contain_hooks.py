"""The W03 hook containment relies on: a refusal's `derived_from` reaches the ledger."""

from __future__ import annotations

import anyio
from contain_support import code_of, rig

from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.policy import CallView, Decision, ResultView, TaskView, combine


class Refuser:
    def __init__(self, pre: Decision, post: Decision) -> None:
        self.pre_decision, self.post_decision = pre, post

    async def start(self, task: TaskView) -> Decision:
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        return self.pre_decision

    async def post(self, call: CallView, result: ResultView) -> Decision:
        return self.post_decision


FENCED = Decision.deny("fenced", code=ErrorCode.FENCED, derived_from=("version:v-1",))


def test_combine_keeps_the_worst_decisions_derived_from() -> None:
    worst = combine([Decision.hold("h"), FENCED, Decision()])
    assert worst.error_code is ErrorCode.FENCED and worst.derived_from == ("version:v-1",)


def test_a_refusal_in_pre_records_derived_from_in_the_tool_result() -> None:
    async def run() -> None:
        async with rig(policy=Refuser(FENCED, Decision())) as r:
            me = await r.task("a1")
            result = await r.call(me, "msg.send", to="a2", body="x")
            assert code_of(result) == "RB_FENCED"
            done = r.of_kind("tool_result")[-1]["payload"]
            assert done["status"] == "error" and done["error_code"] == "RB_FENCED"
            assert done["derived_from"] == ["version:v-1"]
            r.assert_contract()

    anyio.run(run)


def test_a_refusal_in_post_withholds_reads_and_records_derived_from() -> None:
    async def run() -> None:
        async with rig(policy=Refuser(Decision(), FENCED)) as r:
            me = await r.task("a1")
            result = await r.call(me, "store.get", key="invoice:INV-1")
            assert code_of(result) == "RB_FENCED"
            kinds = [e["kind"] for e in r.events()]
            assert kinds == ["task_start", "tool_call", "tool_result"]
            assert r.of_kind("tool_result")[-1]["payload"]["derived_from"] == ["version:v-1"]
            r.assert_contract()

    anyio.run(run)
