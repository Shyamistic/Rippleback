"""The three-way comparison: Rippleback, B1 and B2, each executed on its own fork.

Nothing here is an estimate. Each strategy runs to the end on a fresh World that replays the same
scenario (the simulation's stand-in for a forked copy of the database), and the records it leaves
are compared with the fault-free twin:

- `damage_recall`: the share of records the fault changed that now equal the twin;
- `healthy_retention`: the share of records the fault never touched that still equal the twin.

B1 is `baselines.strategies.B1` (undo the faulty agent's own writes). B2 is
`baselines.strategies.B2` (restore every write since the onset, whoever made it). Neither follows
the closure. B2 here restores and does not rerun any task: `baselines.strategies.B2` has no rerun,
and a rerun of the faulty agent's task would repeat the fault.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from baselines.strategies import SnapshotRestore
from rippleback.closure import closure
from rippleback.contain.rooted import agent_roots
from rippleback.receipt.twin import TwinState
from rippleback.repair.context import RepairContext
from rippleback.repair.executor import incident_epoch
from rippleback.repair.host import SimHost
from rippleback.repair.model import Incident
from rippleback.repair.service import (
    Job,
    RepairService,
    _apply,
    _Recorder,
    _View,
    agent_id_task,
)

__all__ = ["RAN_ON", "STRATEGIES", "compare", "score"]

RAN_ON: Final = (
    "simulation: three fresh in-memory Worlds replay the same scenario, one per strategy; "
    "the records each leaves are compared with the fault-free twin"
)
# (id in the console API, label, strategy name)
STRATEGIES: Final = (
    ("rippleback", "Rippleback: damage-set repair", "rippleback"),
    ("agent-only-undo", "B1: agent-only undo", "B1"),
    ("snapshot-restore", "B2: snapshot restore", "B2"),
)
NOTES: Final = {
    "rippleback": "Executed: fence, plan, approval of every gated step, repair, receipt.",
    "B1": "Executed: undid the faulty agent's own writes and nothing downstream.",
    "B2": "Executed: restored every write since the onset, healthy ones too. No task is rerun.",
}

_ACTIONS: Final = (
    "restored",
    "effects_cancelled",
    "effects_compensated",
    "tasks_redone",
    "tasks_cancelled",
)
Records = Mapping[str, tuple[str, Mapping[str, Any]]]


def score(before: Records, after: Records, twin: Records) -> dict[str, Any]:
    """Wrong and lost records of one strategy, against the fault-free twin."""
    keys = {*before, *after, *twin}
    damaged = {k for k in keys if before.get(k) != twin.get(k)}
    healthy = keys - damaged
    wrong = sorted(k for k in keys if after.get(k) != twin.get(k))
    lost = sorted(k for k in healthy if after.get(k) != twin.get(k))
    fixed = len(damaged) - len(damaged.intersection(wrong))
    return {
        "wrong_records": wrong,
        "healthy_records_lost": lost,
        "wrong_count": len(wrong),
        "healthy_lost_count": len(lost),
        "damage_total": len(damaged),
        "healthy_total": len(healthy),
        "damage_recall": round(fixed / len(damaged), 4) if damaged else 1.0,
        "healthy_retention": round((len(healthy) - len(lost)) / len(healthy), 4)
        if healthy
        else 1.0,
    }


async def compare(twin: TwinState, agent_id: str, token: str) -> list[dict[str, Any]]:
    """Run every strategy on its own fork and score it."""
    return [
        await _fork(name, label, strategy, twin, agent_id, token)
        for name, label, strategy in STRATEGIES
    ]


async def _fork(
    ident: str, label: str, strategy: str, twin: TwinState, agent_id: str, token: str
) -> dict[str, Any]:
    async with SimHost.open(token, twin=twin) as fork:
        before = fork.world.records()
        first = fork.world.ledger.head
        steps = await _run(strategy, fork, agent_id)
        last = fork.world.ledger.head
        result = score(before, fork.world.records(), twin.records)
    return {
        "id": ident,
        "strategy": strategy,
        "label": label,
        "executed": True,
        "steps_applied": steps,
        "ledger_events_appended": (last.seq if last else 0) - (first.seq if first else 0),
        "ran_on": RAN_ON,
        "note": NOTES[strategy],
        **result,
    }


async def _run(strategy: str, fork: SimHost, agent_id: str) -> int:
    service = fork.service
    if strategy == "rippleback":
        job = await service.rollback_agent(agent_id, mode="sound")
        await _finish(job)
        if job.status == "awaiting_approval":
            await service.approve(job.incident_id, {"approved_by": "comparison"})
            job = await service.execute(job.incident_id)
            await _finish(job)
        counts = (job.result or {}).get("counts", {})
        return sum(int(counts.get(k, 0)) for k in _ACTIONS)
    if strategy == "B1":
        job = await service.rollback_agent(agent_id, mode="agent_only")
        await _finish(job)
        return int((job.result or {}).get("counts", {}).get("steps", 0))
    return await _run_b2(service, agent_id)


async def _finish(job: Job) -> None:
    if job.task is not None:
        await job.task
    if job.status == "error":
        raise RuntimeError(f"{job.kind} failed: {job.error}")


async def _run_b2(service: RepairService, agent_id: str) -> int:
    """B2's plan, applied through the repair context like B1's (service._run_b1)."""
    world = service.world
    incident_id = f"rollback-{agent_id}-snapshot-restore"
    incident = service.open_incident(incident_id, tuple(agent_roots(world.view(), agent_id)))
    view = _View(world)
    b2_incident = Incident(
        incident_id,
        incident.run_id,
        (agent_id_task(view, agent_id),),
        incident.onset_seq,
        incident.identified_seq,
        incident.log_range,
    )
    recorder = _Recorder(1)
    b2 = SnapshotRestore()
    b2.execute(b2.plan(b2_incident, view), recorder)
    epoch = incident_epoch(world, incident_id)
    damage = closure(list(incident.roots), world.view(below_epoch=epoch))
    ctx = RepairContext(world, incident, epoch, damage, damage.damage_set_hash)
    await ctx.open()
    try:
        for name, args in recorder.calls:
            await _apply(ctx, name, args)
    finally:
        await ctx.close()
    return len(recorder.calls)
