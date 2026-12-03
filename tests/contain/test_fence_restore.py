"""A gateway restart loses nothing the ledger and the database keep (R2b item 4).

The fences are rebuilt from their `fence` events, and an incident known only by its fence is found
again by the repair service. Containment state that is not in the ledger (the ladder and the
quarantined agents) is saved to PostgreSQL by `ContainmentStore`; that part runs only with
`RB_TEST_PG_DSN`.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from rippleback.contain.fence import FenceManager
from rippleback.contain.ladder import Capability
from rippleback.repair.cascade import run_cascade
from rippleback.repair.service import RepairService
from rippleback.repair.sim import World
from tests.repair.bundles import incident_of


def test_a_new_gateway_rebuilds_the_open_fence_with_the_same_damage_set() -> None:
    async def run() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            fence = await world.core.containment.install_fence(incident.incident_id, incident.roots)
            assert fence.open and len(fence.index.members) > 1
            # What a restarted gateway has: the same ledger and version table, no fence state.
            reborn = FenceManager(world.core, world.version_table)
            matched = reborn.restore()
            assert matched == {incident.incident_id: True}
            again = reborn.fences[incident.incident_id]
            assert again.open and again.epoch == fence.epoch
            assert again.damage_set_hash == fence.damage_set_hash
            assert again.index.members == fence.index.members
            assert again.tasks_by_agent == fence.tasks_by_agent

    asyncio.run(run())


def test_a_released_fence_is_not_rebuilt() -> None:
    async def run() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            await world.core.containment.install_fence(incident.incident_id, incident.roots)
            await world.core.containment.release_fence(incident.incident_id)
            reborn = FenceManager(world.core, world.version_table)
            assert reborn.restore() == {}

    asyncio.run(run())


def test_the_repair_service_finds_an_incident_by_its_fence_after_a_restart() -> None:
    async def run() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            await world.core.containment.install_fence(incident.incident_id, incident.roots)
            service = RepairService(world)  # a service that was never told about the incident
            assert incident.incident_id in service.incidents
            found = service.incidents[incident.incident_id]
            assert found.roots == incident.roots
            assert "no-such-incident" not in service.incidents
            assert service.preview(incident.incident_id)["damage_set_hash"]

    asyncio.run(run())


@pytest.mark.skipif(not os.environ.get("RB_TEST_PG_DSN"), reason="needs RB_TEST_PG_DSN")
def test_the_ladder_and_the_quarantine_are_saved_and_restored() -> None:
    from rippleback.gateway.persist import ContainmentStore

    async def run() -> None:
        dsn = os.environ["RB_TEST_PG_DSN"]
        async with World.open() as world:
            store = ContainmentStore(dsn, world.core)
            store.attach()
            await world.core.containment.hold("task-1", "bank.payout")
            await world.core.containment.freeze(Capability(effect_class="irreversible"))
            await world.core.containment.quarantine("payments", "test")
            await world.core.containment.halt()
        async with World.open() as reborn:
            fresh = ContainmentStore(dsn, reborn.core)
            state = fresh.restore()
            assert state is not None
            ladder = reborn.core.containment.ladder
            assert ladder.halted and len(ladder.holds) == 1 and len(ladder.frozen) == 1
            assert reborn.core.tokens.is_suspended("payments")
            assert reborn.core.agent_state("payments") == "quarantined"
            # leave the shared database as it was
            await reborn.core.containment.resume()
            await reborn.core.containment.release_agent("payments")
            fresh.attach()
            await reborn.core.containment.unhold("task-1", "bank.payout")
            await reborn.core.containment.unfreeze(Capability(effect_class="irreversible"))

    asyncio.run(run())
