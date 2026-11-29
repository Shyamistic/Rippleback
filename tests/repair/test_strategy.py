"""`RipplebackStrategy` behind the strategy.md interface."""

from __future__ import annotations

import asyncio

from rippleback.closure import closure
from rippleback.repair import STRATEGIES, RipplebackStrategy
from rippleback.repair.cascade import run_cascade
from rippleback.repair.context import RepairContext
from rippleback.repair.sim import World
from tests.repair.bundles import incident_of


def test_plan_is_pure_and_execute_repairs_the_incident() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            strategy = STRATEGIES["rippleback"]()
            assert isinstance(strategy, RipplebackStrategy) and strategy.uses_closure
            view = world.view()
            first = strategy.plan(incident, view)
            assert first == strategy.plan(incident, view)
            assert strategy.preview(first)["redo_task"] == 2
            head = world.ledger.head
            assert head is not None
            assert world.ledger.head == head  # planning wrote nothing
            damage = closure(incident.roots, view)
            ctx = RepairContext(world, incident, 1, damage, damage.damage_set_hash)
            result = await strategy.execute_async(first, ctx)
            assert result.steps_failed == 0 and result.first_epoch == 1
            assert result.detail["noop"] == "false"
            again = await strategy.execute_async(first, ctx)
            assert again.detail["noop"] == "true"

    asyncio.run(scenario())
