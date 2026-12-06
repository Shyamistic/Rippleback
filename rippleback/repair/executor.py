"""Execute a repair: plan, run the steps in order, extend by rule R5(b) until nothing changes.

`repair()` is the whole of plan section 3.8 steps 3 to 5 for one incident: it plans from the closure
over the events below the repair epoch, runs restores, effect steps, cancellations and the suffix
redo of every tainted task (`repair.redo`), and then compares each redone suffix's footprint
with the original's. A difference names tasks that observed it (closure_spec.md section 5.1);
they join the roots as `repair_extension` roots, the fence is extended and the loop runs again
for the new members, until a round adds no root (decision D00-33). Running it again on a
repaired incident finds every step logged `done` and does nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from rippleback.closure import ClosureView, DamageSet, Footprint, closure, damage_set_hash
from rippleback.contain.service import default_inbox
from rippleback.effects.outbox import EffectConflictError

from .context import RepairContext
from .model import Incident, RedoOutcome, RedoSpec, RepairError, RepairPlan, StepPlan
from .planner import EXTERNAL_DEPENDENT, NOT_REDONE, plan
from .redo import RedoScheduler, differences
from .sim import World

DONE = frozenset({"done", "skipped"})


@dataclass(slots=True)
class Repaired:
    """The outcome of `repair`: the context holds the per-step records the receipt is built from."""

    ctx: RepairContext
    plan: RepairPlan
    roots: list[str]
    noop: bool
    rounds: int


def incident_epoch(world: World, incident_id: str) -> int:
    """The epoch of the incident's repair: its fence's, or the one its steps already carry, or the
    next unused one."""
    fence = world.core.containment.fences.fences.get(incident_id)
    if fence is not None:
        return fence.epoch
    events = world.ledger.events()
    for event in events:
        payload: Mapping[str, Any] = event["payload"]  # type: ignore[assignment]
        if event["kind"] == "repair_step" and payload.get("incident_id") == incident_id:
            return int(event.get("epoch", 0))  # type: ignore[call-overload,no-any-return]
    return 1 + max((int(e.get("epoch", 0)) for e in events), default=0)  # type: ignore[call-overload]


def effect_states(world: World, damage: DamageSet) -> dict[str, str]:
    """The outbox state of every damaged effect, by reference."""
    states: dict[str, str] = {}
    for member in damage:
        if member.ref.startswith("effect:"):
            record = world.outbox.get(member.ref.split(":", 1)[1])
            # The plan must not change because an earlier run of it already acted: a cancelled
            # effect was held when the fence went up, a compensated one had been released.
            mapped = {"released": "executed", "cancelled": "held", "compensated": "executed"}
            states[member.ref] = mapped.get(record.state, record.state)
    return states


def step_target(step: StepPlan) -> str:
    """The `repair_step` target a plan step logs under (a record step logs its tainted version)."""
    if step.kind in {"restore", "tombstone"}:
        tainted = step.detail.split("tainted=", 1)[1].split(",")[0].strip()
        return tainted
    return step.target


def _strings(value: object) -> set[str]:
    return {str(item) for item in value} if isinstance(value, (list, tuple)) else set()


def observers(
    view: ClosureView, changed: Mapping[str, set[Any]], tau: int, exclude: Iterable[str]
) -> set[str]:
    """Tasks of the view, not already in C, that observed a footprint difference after `tau`
    (closure_spec.md section 5.1 step 3)."""
    keys = (
        {k for k, _ in changed.get("writes", set())}
        | set(changed.get("present", set()))
        | set(changed.get("absent", set()))
    )
    tables = {k.split(":", 1)[0] for k in keys}
    inboxes = {default_inbox(str(agent)) for agent, _ in changed.get("messages", set())}
    queues = {str(role) for role, _ in changed.get("spawns", set())}
    skip = set(exclude)
    found: set[str] = set()
    for event in view.events_in_seq_order():
        if event.seq <= tau or event.task_id is None or f"task:{event.task_id}" in skip:
            continue
        p = event.payload
        if event.kind == "read":
            if p.get("primitive") == "queue_claim":
                if str(p.get("queue")) in inboxes | queues:
                    found.add(f"task:{event.task_id}")
            elif keys & _strings(p.get("record_keys")):
                found.add(f"task:{event.task_id}")
        elif event.kind == "predicate_read" and str(p.get("table")) in tables:
            found.add(f"task:{event.task_id}")
    return found


async def repair(
    world: World,
    incident: Incident,
    *,
    approve_below_minor: int | None = None,
    cancel_root_tasks: bool = False,
    roots: Iterable[str] | None = None,
) -> Repaired:
    """Repair the incident: every damaged record, effect and task, and nothing else."""
    epoch = incident_epoch(world, incident.incident_id)
    all_roots = list(roots if roots is not None else incident.roots)
    fences = world.core.containment.fences
    if fences.fences.get(incident.incident_id) is None:
        await fences.install(incident.incident_id, all_roots)
        epoch = incident_epoch(world, incident.incident_id)
    view = world.view(below_epoch=epoch)
    damage = closure(all_roots, view)
    ctx = RepairContext(world, incident, epoch, damage, damage_set_hash(damage.refs))
    await ctx.open()
    first_plan: RepairPlan | None = None
    noop = True
    rounds = 0
    try:
        while True:
            ctx._view_cache = None
            view = world.view(below_epoch=epoch)
            damage = closure(all_roots, view)
            ctx.damage, ctx.damage_set_hash = damage, damage_set_hash(damage.refs)
            kwargs: dict[str, Any] = {}
            if approve_below_minor is not None:
                kwargs["approve_below_minor"] = approve_below_minor
            rplan = plan(
                damage,
                view,
                incident,
                effect_states=effect_states(world, damage),
                cancel_root_tasks=cancel_root_tasks,
                extension_roots=frozenset(all_roots) - frozenset(incident.roots),
                **kwargs,
            )
            first_plan = first_plan or rplan
            did = await _run_steps(ctx, rplan)
            noop = noop and not did
            added = await _extend(ctx, view, damage, all_roots, rounds + 1)
            if not added:
                break
            rounds += 1
            all_roots.extend(sorted(added))
            await fences.install(incident.incident_id, all_roots)
        assert first_plan is not None
        return Repaired(ctx, rplan, all_roots, noop, rounds)
    finally:
        await ctx.close()


async def _run_steps(ctx: RepairContext, rplan: RepairPlan) -> bool:
    """Run the plan's steps that are not already done. True when anything ran."""
    logged = ctx.logged_steps()
    ran = False
    redo: list[StepPlan] = []
    for step in rplan.steps:
        target = step_target(step)
        if logged.get((_log_kind(step), target)) in DONE:
            continue
        if step.kind == "redo_task":
            if logged.get(("open_item", target)) in DONE:  # recorded as not redone (D00-73)
                continue
            redo.append(step)
            continue
        approver = ctx.approved_by(step) if step.needs_approval else None
        if step.needs_approval and approver is None and step.kind != "open_item":
            if logged.get((_log_kind(step), target)) != "open":
                await ctx.log_step(step.kind, target, "open", "awaiting operator approval")
                ran = True
            ctx.pending_approval(step)
            continue
        ran = True
        await _one(ctx, step, approver)
    if redo:
        ran = True
        specs = [RedoSpec(s.target, int(s.from_seq or 1)) for s in redo]
        make = getattr(ctx.world, "redo_scheduler", None)  # the real stack serves containers
        scheduler = make(ctx, specs) if make is not None else RedoScheduler(ctx, specs)
        outcomes = await scheduler.run()
        ctx.outcomes.extend(outcomes)
    return ran


def _log_kind(step: StepPlan) -> str:
    return step.kind


async def _one(ctx: RepairContext, step: StepPlan, approver: str | None) -> None:
    kind = step.kind
    if kind == "restore":
        await ctx.restore_record(step, tombstone=False)
    elif kind == "tombstone":
        await ctx.restore_record(step, tombstone=True)
    elif kind == "cancel_effect":
        try:
            await ctx.cancel_effect(step.target)
        except EffectConflictError:
            await ctx.compensate_effect(step.target, "refund", approver)
    elif kind == "compensate_effect":
        mode = "reversal" if "mode=reversal" in step.detail else "refund"
        await ctx.compensate_effect(step.target, mode, approver)
    elif kind == "cancel_task":
        await ctx.cancel_task(step.target)
    elif kind == "open_item" and step.detail.startswith(EXTERNAL_DEPENDENT):
        await ctx.depends_on_external_task(step.target, step.detail)
    elif kind == "open_item" and step.detail.startswith(NOT_REDONE):
        await ctx.not_redone_task(step.target, step.detail)
    elif kind == "open_item":
        await ctx.open_item(
            step.target,
            step.detail,
            "operator correction",
            approval="granted"
            if approver
            else ("pending" if step.needs_approval else "not_required"),
            amount_minor=step.amount_minor,
        )
    else:
        raise RepairError(f"unknown step kind {kind}")


async def _extend(
    ctx: RepairContext,
    view: ClosureView,
    damage: DamageSet,
    roots: list[str],
    round_number: int,
) -> set[str]:
    """Rule R5(b): the tasks that observed a footprint difference of a redone suffix."""
    added: set[str] = set()
    while ctx.outcomes:
        outcome: RedoOutcome = ctx.outcomes.pop(0)
        from_seq = ctx.redone[outcome.task][1]
        original: Footprint = view.footprint(outcome.task.split(":", 1)[1], from_seq)
        changed = differences(original, outcome.footprint)
        if changed:
            added |= observers(view, changed, from_seq, set(damage.refs) | set(roots))
    for root in sorted(added):
        seq = await ctx.log_step(
            "extend",
            root,
            "done",
            "a redone task's footprint changed and this task observed it (rule R5(b))",
            round=round_number,
        )
        ctx.extension_roots[root] = seq
        ctx.r5_rounds = round_number
    return added
