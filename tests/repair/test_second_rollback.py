"""R5b: a second rollback of an agent, after the first was finished, is its own incident."""

from __future__ import annotations

import asyncio

from rippleback.repair.cascade import run_cascade
from rippleback.repair.service import RepairService
from rippleback.repair.sim import World


def test_a_rollback_after_a_finished_one_gets_a_new_incident_id() -> None:
    async def scenario() -> tuple[list[str], list[str]]:
        async with World.open() as world:
            await run_cascade(world)
            service = RepairService(world)
            first = await service.rollback_agent("vendor-master")
            assert first.task is not None
            await first.task
            retry = await service.rollback_agent("vendor-master")
            assert retry.job_id
            # the fence is still open: the same incident
            same = sorted(service.incidents)
            await world.core.containment.release_fence("rollback-vendor-master")
            later = await service.rollback_agent("vendor-master")
            assert later.task is not None
            await later.task
            assert later.job_id != first.job_id
            return same, sorted(service.incidents)

    same, incidents = asyncio.run(scenario())
    assert same == ["rollback-vendor-master"]
    assert "rollback-vendor-master-2" in incidents
