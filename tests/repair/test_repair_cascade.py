"""Repair of the F05 vendor-bank cascade on the real gateway, store and outbox."""

from __future__ import annotations

import asyncio
from typing import Any

from rippleback.closure import closure
from rippleback.repair.cascade import GOOD_ACCOUNT, Cascade, run_cascade
from rippleback.repair.executor import Repaired, repair
from rippleback.repair.model import Incident
from rippleback.repair.sim import World


def incident_of(world: World, cascade: Cascade) -> Incident:
    assert cascade.root is not None
    head = world.ledger.head
    assert head is not None
    return Incident("inc_0007", "run_sim", (cascade.root,), 1, head.seq, (1, head.seq))


def values(state: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {k: v for k, v in state.items() if not k.startswith("memory:")}


async def twin_state() -> dict[str, dict[str, Any]]:
    async with World.open() as twin:
        await run_cascade(twin, faulty_vendor=None)
        return values(twin.state())


def test_a_held_payout_is_cancelled_and_the_cascade_is_repaired_like_the_twin() -> None:
    async def scenario() -> tuple[Repaired, dict[str, Any], dict[str, Any], list[Any]]:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            result = await repair(world, incident)
            statement = world.bank.statement()["entries"]
            return result, values(world.state()), await twin_state(), statement

    result, repaired, twin, statement = asyncio.run(scenario())
    assert repaired == twin
    assert repaired["vendor_bank_account:VBA-V1"]["account_number"] == f"{GOOD_ACCOUNT}-V1"
    assert not result.noop and result.rounds == 0
    kinds = [s[0] for s in result.ctx.steps]
    assert "cancel_effect" in kinds and kinds.count("redo_task") == 2
    assert statement == []  # held payouts never reached the bank
    assert not result.ctx.open_items


def test_a_released_payout_waits_for_approval_then_is_refunded_with_the_comp_key() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            world.clock.advance(120)  # past the payout hold window: both payouts reach the bank
            released = await world.release_due()
            assert len(released) == 2
            incident = incident_of(world, cascade)
            first = await repair(world, incident)
            # The refund needs an operator: nothing moved, and the payout is an open item.
            effect = next(r for r in first.ctx.damage if r.ref.startswith("effect:")).ref
            assert effect in first.ctx.open_items
            assert first.ctx.open_items[effect].approval == "pending"
            assert [e["entry_type"] for e in world.bank.statement()["entries"]] == ["payment"] * 2
            digest = first.ctx.damage_set_hash
            await world.core.approvals.record(
                incident.incident_id, approved_by="operator-1", damage_set_hash=digest
            )
            second = await repair(world, incident)
            assert not second.ctx.open_items
            entries = world.bank.statement()["entries"]
            refund = next(e for e in entries if e["entry_type"] == "refund")
            payout = next(
                e
                for e in entries
                if e["entry_type"] == "payment" and e["entry_id"] == refund["refund_of"]
            )
            assert refund["idempotency_key"] == f"rb-comp:inc_0007:1:{effect.split(':', 1)[1]}"
            assert refund["amount_minor"] == -payout["amount_minor"]
            steps = {(s[0], s[2]) for s in second.ctx.steps}
            assert ("compensate_effect", "done") in steps
            # the redone payment pays the right account; its payout is a new, held effect
            assert world.state()["payment:PMT-INV1"]["payee_account_id"].startswith(GOOD_ACCOUNT)
            again = await repair(world, incident)
            assert again.noop

    asyncio.run(scenario())


def test_a_second_repair_is_a_no_op() -> None:
    async def scenario() -> tuple[int, int, bool]:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            await repair(world, incident)
            head = world.ledger.head
            assert head is not None
            again = await repair(world, incident)
            tail = world.ledger.head
            assert tail is not None
            return head.seq, tail.seq, again.noop

    before, after, noop = asyncio.run(scenario())
    assert noop
    # the second run opens and ends its own repair task and logs no step
    assert after - before <= 2


def test_the_damage_set_the_repair_used_is_the_closure_of_the_roots() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            result = await repair(world, incident)
            expected = closure(list(incident.roots), world.view(below_epoch=1))
            assert result.ctx.damage.refs == expected.refs

    asyncio.run(scenario())
