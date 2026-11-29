"""`RipplebackStrategy`: damage-led repair behind the `RepairStrategy` interface (strategy.md).

`plan` is pure: it computes the closure of the incident's roots over the view and plans from it
(rule 1). `execute_async` runs the plan in a repair epoch through the gateway (rules 2, 3, 7, 8, 9):
restores, effect steps, suffix redo in event order and the R5 extension loop. The interface's
`execute` is synchronous; the repair itself is not, because every write is a gateway call, so
`execute` is a thin wrapper that runs `execute_async` when no event loop is running.
"""

from __future__ import annotations

import asyncio
from typing import ClassVar

from baselines.strategies import Incident, StrategyPlan, StrategyResult
from rippleback.closure import ClosureView, closure

from .context import RepairContext
from .executor import repair
from .planner import plan as make_plan


class RipplebackStrategy:
    """Restore every tainted version, cancel or compensate tainted effects, redo every tainted
    task from its first tainted input, and extend by rule R5 until no footprint changes."""

    name: ClassVar[str] = "rippleback"
    uses_closure: ClassVar[bool] = True

    def plan(self, incident: Incident, view: ClosureView) -> StrategyPlan:
        damage = closure(incident.roots, view)
        return make_plan(damage, view, incident).strategy_plan

    def preview(self, plan: StrategyPlan) -> dict[str, int]:
        return dict(plan.preview)

    async def execute_async(self, plan: StrategyPlan, ctx: RepairContext) -> StrategyResult:
        if plan.incident_id != ctx.incident.incident_id:
            raise ValueError("the plan belongs to another incident")
        result = await repair(ctx.world, ctx.incident)
        steps = result.ctx.steps
        failed = sum(1 for _, _, outcome, _ in steps if outcome == "failed")
        open_items = sum(1 for _, _, outcome, _ in steps if outcome == "open")
        last = steps[-1][3] if steps else 0
        return StrategyResult(
            self.name,
            plan.incident_id,
            len(steps) - failed - open_items,
            failed,
            open_items,
            result.ctx.epoch,
            last,
            {"r5_rounds": str(result.rounds), "noop": str(result.noop).lower()},
        )

    def execute(self, plan: StrategyPlan, ctx: RepairContext) -> StrategyResult:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.execute_async(plan, ctx))
        raise RuntimeError("an event loop is running here: await execute_async instead")
