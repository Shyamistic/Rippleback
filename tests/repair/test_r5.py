"""Rule R5(b): an omission fault is caught at repair time, by the footprint of the redo."""

from __future__ import annotations

import asyncio

from rippleback.closure import closure
from rippleback.repair.executor import repair
from rippleback.repair.model import Incident
from rippleback.repair.sim import World
from tests.repair.omission import run_omission


def test_the_closure_misses_the_consumer_and_the_extension_finds_it() -> None:
    async def scenario() -> None:
        async with World.open() as twin:
            await run_omission(twin, faulty=False)
            expected = twin.state()
        async with World.open() as world:
            root = await run_omission(world)
            assert root is not None
            head = world.ledger.head
            assert head is not None
            incident = Incident("inc_r5", "run", (root,), 1, head.seq, (1, head.seq))
            consumer = next(
                e["task_id"]
                for e in world.ledger.events()
                if e["kind"] == "task_start" and e["payload"]["role"] == "consumer"  # type: ignore[index,call-overload]
            )
            assert f"task:{consumer}" not in closure([root], world.view()).refs
            result = await repair(world, incident)
            assert result.rounds == 1
            assert result.roots[-1] == f"task:{consumer}"
            assert world.state() == expected
            steps = [s for s in result.ctx.steps if s[0] == "extend"]
            assert [s[1] for s in steps] == [f"task:{consumer}"]
            again = await repair(world, incident)
            assert again.noop

    asyncio.run(scenario())
