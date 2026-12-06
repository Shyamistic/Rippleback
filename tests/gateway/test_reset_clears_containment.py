"""R5b: a reset leaves no quarantine, freeze or fence behind (control_ops `_clear_containment`)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from rippleback.gateway.control_ops import OpsRoutes
from rippleback.repair.cascade import EVIL_ACCOUNT, bank_change, seed_finance
from rippleback.repair.sim import World


async def scenario() -> tuple[list[str], list[str], list[str]]:
    async with World.open() as world:
        seed_finance(world, {"INV1": "V1"})
        await world.run_task("vendor-master", "vendor_master", bank_change("V1", EVIL_ACCOUNT))
        containment = world.core.containment
        await containment.quarantine("vendor-master", "test")
        await containment.freeze_agent("vendor-master", "test")
        before = [a for a in world.core.agents if containment.agent_state(a) != "running"]
        # the two roots the monitor named for the agent, as fence_agent finds them
        await containment.fence_agent("inc-reset", "vendor-master")
        assert [f.incident_id for f in containment.fences.open_fences()] == ["inc-reset"]
        routes: Any = SimpleNamespace(core=world.core)
        await OpsRoutes._clear_containment(routes)
        after = [a for a in world.core.agents if containment.agent_state(a) != "running"]
        open_fences = [f.incident_id for f in containment.fences.open_fences()]
        return before, after, open_fences


def test_a_reset_releases_quarantines_freezes_and_fences() -> None:
    before, after, open_fences = asyncio.run(scenario())
    assert before == ["vendor-master"]
    assert after == [] and open_fences == []
