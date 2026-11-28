"""The ladder: hold one action, quarantine one agent, freeze a capability, halt at a safe point."""

from __future__ import annotations

import anyio
import pytest
from contain_support import code_of, rig, structured, write_status

from rippleback.contain import Capability, ReleaseRefused
from rippleback.gateway.core import TaskRefused
from rippleback.gateway.errors import ErrorCode

PAY = {"vendor_account": "ACME-1", "amount": {"amount_minor": 5000, "currency": "INR"}}


def test_quarantining_one_agent_leaves_a_clean_lane_running() -> None:
    async def run() -> None:
        async with rig() as r:
            c = r.core.containment
            bad, lane = await r.task("a1"), await r.task("b1")
            first = await c.quarantine("a1", "two signals")
            assert first.changed and first.state == "quarantined"
            assert first.tasks == [f"task:{bad.task_id}"]
            again = await c.quarantine("a1")
            assert not again.changed and again.state == "quarantined"
            stopped = await r.call(bad, "store.get", key="invoice:INV-1")
            assert code_of(stopped) == "RB_QUARANTINED"
            with pytest.raises(TaskRefused) as refused:
                await r.core.start_task("a1", "worker")
            assert refused.value.code is ErrorCode.QUARANTINED
            # The clean lane keeps reading, writing and messaging, also to the quarantined agent.
            await write_status(r, lane, "invoice:INV-2", "paid")
            assert not (await r.call(lane, "msg.send", to="a1", body="later")).is_error
            # Its inbox is held: nobody else can drain it while it is quarantined.
            other = await r.task("c1")
            claim = await r.call(other, "queue.claim", queue="inbox.a1")
            assert code_of(claim) == "RB_HELD"
            assert r.core.agent_state("a1") == "quarantined"
            assert r.core.agent_state("b1") == "running"
            health = r.core.health()
            assert health["agents"] == {"running": 2, "quarantined": 1, "frozen": 0}
            assert health["containment"]["quarantined_agents"] == ["a1"]
            released = await c.release_agent("a1")
            assert released.changed and released.state == "running"
            assert not (await c.release_agent("a1")).changed
            assert not (await r.call(bad, "store.get", key="invoice:INV-1")).is_error
            got = await r.call(other, "queue.claim", queue="inbox.a1")
            assert not got.is_error
            r.assert_contract()

    anyio.run(run)


def test_release_is_refused_in_plain_words_while_an_open_fence_covers_the_agents_work() -> None:
    async def run() -> None:
        async with rig() as r:
            c = r.core.containment
            bad = await r.task("a1")
            await write_status(r, bad, "invoice:INV-1", "tampered")
            await c.quarantine("a1")
            await c.fence_agent("inc_0012", "a1")
            assert c.covering("a1") == ["inc_0012"]
            with pytest.raises(ReleaseRefused) as refused:
                await c.release_agent("a1")
            assert str(refused.value) == (
                "This agent still has tainted work under an open fence; "
                "repair incident inc_0012 first."
            )
            assert r.core.agent_state("a1") == "quarantined"
            await c.release_fence("inc_0012")
            assert (await c.release_agent("a1")).state == "running"

    anyio.run(run)


def test_freezing_one_agent_holds_its_changes_and_keeps_its_reads() -> None:
    async def run() -> None:
        async with rig() as r:
            c = r.core.containment
            me, lane = await r.task("a1"), await r.task("b1")
            first = await c.freeze_agent("a1")
            assert first.changed and first.state == "frozen"
            assert not (await c.freeze_agent("a1")).changed
            assert not (await r.call(me, "store.get", key="invoice:INV-1")).is_error
            sent = await r.call(me, "msg.send", to="b1", body="x")
            assert code_of(sent) == "RB_HELD" and structured(sent)["retryable"] is True
            assert not (await r.call(lane, "msg.send", to="a1", body="x")).is_error
            assert r.core.health()["agents"]["frozen"] == 1
            await c.release_agent("a1")
            assert not (await r.call(me, "msg.send", to="b1", body="x")).is_error

    anyio.run(run)


def test_freezing_a_capability_holds_it_for_everyone() -> None:
    async def run() -> None:
        async with rig() as r:
            c = r.core.containment
            payouts = Capability(tool="bank.payout")
            assert await c.freeze(payouts) and not await c.freeze(payouts)
            for agent in ("a1", "b1"):
                me = await r.task(agent)
                paid = await r.call(me, "bank.payout", idempotency_key=agent, **PAY)
                assert code_of(paid) == "RB_HELD"
                await write_status(r, me, "invoice:INV-2", f"seen-{agent}")
            kw = {"kind": "bank.payout", "effect_class": "irreversible", "agent_id": "a1"}
            assert not c.effect_releasable("effect:e-x", **kw)
            irreversible = Capability(effect_class="irreversible")
            assert await c.freeze(irreversible) and await c.unfreeze(payouts)
            assert not c.effect_releasable("effect:e-x", **kw)
            assert await c.unfreeze(irreversible) and not await c.unfreeze(irreversible)
            me = await r.task("a1")
            assert not (await r.call(me, "bank.payout", idempotency_key="k", **PAY)).is_error
            assert c.effect_releasable("effect:e-x", **kw)

    anyio.run(run)


def test_holding_one_action_holds_only_that_tasks_matching_calls() -> None:
    async def run() -> None:
        async with rig() as r:
            c = r.core.containment
            me, other = await r.task("a1"), await r.task("b1")
            assert await c.hold(me.task_id or "", "bank.payout")
            assert not await c.hold(me.task_id or "", "bank.payout")
            held = await r.call(me, "bank.payout", idempotency_key="k1", **PAY)
            assert code_of(held) == "RB_HELD"
            assert not (await r.call(me, "msg.send", to="b1", body="x")).is_error
            assert not (await r.call(other, "bank.payout", idempotency_key="k2", **PAY)).is_error
            assert await c.unhold(me.task_id or "", "bank.payout")
            assert not (await r.call(me, "bank.payout", idempotency_key="k1", **PAY)).is_error

    anyio.run(run)


def test_a_safe_point_halt_stops_new_tasks_and_every_running_call() -> None:
    async def run() -> None:
        async with rig() as r:
            c = r.core.containment
            me = await r.task("a1")
            assert await c.halt() and not await c.halt()
            with pytest.raises(TaskRefused) as refused:
                await r.core.start_task("b1", "worker")
            assert refused.value.code is ErrorCode.HELD
            assert code_of(await r.call(me, "store.get", key="invoice:INV-1")) == "RB_HELD"
            assert code_of(await r.call(me, "msg.send", to="b1", body="x")) == "RB_HELD"
            kw = {"kind": "mail.send", "effect_class": "irreversible", "agent_id": "a1"}
            assert not c.effect_releasable("effect:e-1", **kw)
            assert r.core.health()["containment"]["halted"] is True
            assert await c.resume() and not await c.resume()
            assert not (await r.call(me, "store.get", key="invoice:INV-1")).is_error
            assert (await r.core.start_task("b1", "worker")) is not None

    anyio.run(run)
