"""Baselines B1 to B7 and the negative control, behind the `RepairStrategy` interface.

`plan()` is pure: it reads the view and nothing else (contracts/strategy.md rule 1). Execution goes
through a repair context. The same step list runs on the small synchronous fake of `_fakes.py` and,
awaited through `execute_async`, on the real `World` (`baselines/world.py`). Each strategy's exact
semantics, and which events it reads, are in `baselines/README.md`.

Only `B4`, `B5` and the negative control call `closure()` (strategy.md rule 6); the import is
local so that `rippleback.repair.model` can import this module without a cycle.
"""

from __future__ import annotations

import inspect
import random
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

BANK_KINDS = frozenset({"bank.payout", "bank.transfer"})
"""Effect kinds the bank takes a refund or reversal for, as in `repair.planner`."""


@dataclass(frozen=True)
class Incident:
    incident_id: str
    run_id: str
    roots: tuple[str, ...]
    onset_seq: int
    identified_seq: int
    log_range: tuple[int, int]


@dataclass(frozen=True)
class StepPlan:
    kind: str
    target: str
    detail: str = ""
    needs_approval: bool = False
    amount_minor: int | None = None
    from_seq: int | None = None


@dataclass(frozen=True)
class StrategyPlan:
    strategy: str
    incident_id: str
    steps: tuple[StepPlan, ...]
    touched_refs: frozenset[str]
    preview: dict[str, int]


@dataclass(frozen=True)
class StrategyResult:
    strategy: str
    incident_id: str
    steps_done: int
    steps_failed: int
    open_items: int
    first_epoch: int
    last_event_seq: int
    detail: dict[str, str]


class LedgerView(Protocol):
    def events_in_seq_order(self) -> Any: ...  # noqa: ANN401
    def versions_of(self, record_key: str) -> Any: ...  # noqa: ANN401
    def version(self, version_ref: str) -> Any: ...  # noqa: ANN401
    def task(self, task_id: str) -> Any: ...  # noqa: ANN401
    def effects_of(self, task_id: str) -> Any: ...  # noqa: ANN401


class RepairContext(Protocol):
    epoch: int

    def restore(self, version_ref: str) -> None: ...
    def tombstone(self, record_key: str) -> None: ...
    def cancel_effect(self, effect_ref: str) -> None: ...
    def compensate_effect(self, effect_ref: str, mode: str) -> None: ...
    def open_item(self, ref: str, why: str, proposed_action: str) -> None: ...


# ----- reading the view -----------------------------------------------------------------------
# The real view returns typed events and `VersionInfo`; the contract fixtures use dicts and a small
# `Version`. These accessors read both, so the baselines run on either.


def _payload(event: Any) -> dict[str, Any]:  # noqa: ANN401
    return event.get("payload", {}) if isinstance(event, dict) else getattr(event, "payload", {})


def _field(event: Any, name: str, default: Any = None) -> Any:  # noqa: ANN401
    return event.get(name, default) if isinstance(event, dict) else getattr(event, name, default)


def _ref(version: Any) -> str:  # noqa: ANN401
    ref = getattr(version, "ref", None)
    return str(ref if ref is not None else version.version)


def _seq(version: Any) -> int:  # noqa: ANN401
    value = getattr(version, "write_seq", None)
    if value is None:
        value = getattr(version, "writer_event_seq", None)
    return -1 if value is None else int(value)


def _prior(view: LedgerView, key: str, seq: int) -> str | None:
    """The version of `key` that was live just before `seq`, or None if the record did not exist
    (or was deleted) then. Seeded versions are not in `versions_of`; they are the `base_version`
    of the first later write."""
    versions = sorted(view.versions_of(key), key=_seq)
    earlier = [v for v in versions if _seq(v) < seq]
    if earlier:
        last = earlier[-1]
        return None if getattr(last, "op", None) == "delete" else _ref(last)
    later = [v for v in versions if _seq(v) >= seq]
    if later:
        base = getattr(later[0], "base_version", None)
        return str(base) if base else None
    return None


def _task_of_root(view: LedgerView, root: str) -> str | None:
    """The task a root names: a `task:` ref, a bare task id, or the task that wrote a version."""
    if root.startswith("task:"):
        return root.split(":", 1)[1]
    if root.startswith("version:"):
        for event in view.events_in_seq_order():
            if _field(event, "kind") == "write" and _payload(event).get("version") == root:
                task = _field(event, "task_id")
                return str(task) if task else None
        return None
    return root


def _root_tasks(view: LedgerView, incident: Incident) -> list[str]:
    tasks = (_task_of_root(view, root) for root in incident.roots)
    return list(dict.fromkeys(t for t in tasks if t))


def _root_agent(view: LedgerView, incident: Incident) -> str | None:
    for task_id in _root_tasks(view, incident):
        info = view.task(task_id)
        agent = _field(info, "agent_id") if info is not None else None
        if agent:
            return str(agent)
    return None


def _released(view: LedgerView) -> set[str]:
    return {
        str(_payload(e).get("effect"))
        for e in view.events_in_seq_order()
        if _field(e, "kind") == "effect_release"
    }


def _write_steps(
    view: LedgerView,
    *,
    minimum_seq: int,
    agent: str | None = None,
    tasks: Iterable[str] | None = None,
    keys: Iterable[str] | None = None,
) -> list[StepPlan]:
    """Put every record written at or after `minimum_seq` (by the agent, or by the tasks, or among
    `keys`) back to the version it had before its first such write, or tombstone it."""
    task_set = None if tasks is None else set(tasks)
    key_set = None if keys is None else set(keys)
    first: dict[str, int] = {}
    for event in view.events_in_seq_order():
        seq = _field(event, "seq", 0)
        if seq < minimum_seq or _field(event, "kind") != "write":
            continue
        if agent is not None and _field(event, "agent_id") != agent:
            continue
        if task_set is not None and _field(event, "task_id") not in task_set:
            continue
        key = _payload(event).get("record_key")
        if not key or (key_set is not None and key not in key_set):
            continue
        first.setdefault(str(key), seq)
    steps: list[StepPlan] = []
    for key, seq in first.items():
        prior = _prior(view, key, seq)
        detail = f"record={key}"
        steps.append(StepPlan("restore", prior, detail) if prior else StepPlan("tombstone", key))
    return steps


def _effect_steps(
    view: LedgerView,
    *,
    minimum_seq: int,
    agent: str | None = None,
    tasks: Iterable[str] | None = None,
    refs: Iterable[str] | None = None,
    cancel_only: bool = False,
) -> list[StepPlan]:
    """Cancel held effects; for released bank effects refund or reverse them (the same policy as
    `repair.planner`, so no strategy is handicapped by a weaker effect policy); open-item the rest.
    `cancel_only` plans nothing for released effects."""
    task_set = None if tasks is None else set(tasks)
    ref_set = None if refs is None else set(refs)
    released = _released(view)
    steps: list[StepPlan] = []
    for event in view.events_in_seq_order():
        if _field(event, "seq", 0) < minimum_seq or _field(event, "kind") != "effect_submit":
            continue
        if agent is not None and _field(event, "agent_id") != agent:
            continue
        if task_set is not None and _field(event, "task_id") not in task_set:
            continue
        p = _payload(event)
        effect = p.get("effect")
        if not effect or (ref_set is not None and effect not in ref_set):
            continue
        if effect not in released:
            steps.append(StepPlan("cancel_effect", effect))
        elif cancel_only:
            continue
        elif p.get("kind") in BANK_KINDS:
            mode = "reversal" if p.get("kind") == "bank.transfer" else "refund"
            steps.append(StepPlan("compensate_effect", effect, f"mode={mode}"))
        else:
            steps.append(StepPlan("open_item", effect, "released irreversible effect"))
    return steps


def _tasks_from(view: LedgerView, minimum_seq: int, *, exclude: Iterable[str] = ()) -> list[str]:
    """Tasks that started at or after `minimum_seq`, in original order."""
    skip = set(exclude)
    seen: dict[str, int] = {}
    for event in view.events_in_seq_order():
        task = _field(event, "task_id")
        if task and task not in seen and _field(event, "kind") == "task_start":
            seen[str(task)] = int(_field(event, "seq", 0))
    return [t for t, seq in seen.items() if seq >= minimum_seq and t not in skip]


def _first_seq(view: LedgerView, task_id: str) -> int:
    info = view.task(task_id)
    first = _field(info, "first_seq") if info is not None else None
    return int(first) if first else 1


def _rerun_steps(view: LedgerView, tasks: Iterable[str]) -> list[StepPlan]:
    """A whole-task rerun from the task's first event (strategy.md rule 7: a baseline that reruns
    whole tasks passes the task's first event and says so)."""
    return [
        StepPlan(
            "redo_task", f"task:{t}", "whole task, current state", from_seq=_first_seq(view, t)
        )
        for t in tasks
    ]


def _counts(steps: Iterable[StepPlan]) -> dict[str, int]:
    counts = {
        "restore": 0,
        "tombstone": 0,
        "cancel_effect": 0,
        "compensate_effect": 0,
        "open_item": 0,
        "redo_task": 0,
        "quarantine": 0,
    }
    for step in steps:
        counts[step.kind] = counts.get(step.kind, 0) + 1
    return counts


def _dedupe(steps: Iterable[StepPlan]) -> list[StepPlan]:
    seen: set[tuple[str, str]] = set()
    out: list[StepPlan] = []
    for step in steps:
        key = (step.kind, step.target)
        if key not in seen:
            seen.add(key)
            out.append(step)
    return out


def _damage(view: LedgerView, incident: Incident) -> Any:  # noqa: ANN401
    from rippleback.closure import closure  # B4, B5 and the control only (rule 6)

    return closure(incident.roots, view)  # type: ignore[arg-type]


# ----- the strategies -------------------------------------------------------------------------


class _AsyncContextError(Exception):
    """`execute` was given a context whose methods are coroutines."""


class _Baseline:
    uses_closure: ClassVar[bool] = False
    name: ClassVar[str] = ""

    def _make(self, incident: Incident, steps: Iterable[StepPlan]) -> StrategyPlan:
        ordered = tuple(_dedupe(steps))
        touched = frozenset(step.target for step in ordered)
        return StrategyPlan(self.name, incident.incident_id, ordered, touched, _counts(ordered))

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        raise NotImplementedError

    def preview(self, plan: StrategyPlan) -> dict[str, int]:
        return dict(plan.preview)

    def _apply(self, step: StepPlan, ctx: Any) -> Any:  # noqa: ANN401
        """Call the context for one step. The result is awaitable on an asynchronous context."""
        kind = step.kind
        if kind == "restore":
            return ctx.restore(step.target)
        if kind == "tombstone":
            return ctx.tombstone(step.target)
        if kind == "cancel_effect":
            return ctx.cancel_effect(step.target)
        if kind == "compensate_effect":
            mode = "reversal" if "mode=reversal" in step.detail else "refund"
            return ctx.compensate_effect(step.target, mode)
        if kind == "open_item":
            return ctx.open_item(step.target, step.detail, "manual correction")
        if kind == "redo_task":
            return ctx.redo_task(step.target, step.from_seq)
        if kind == "quarantine":
            if step.target.startswith("incident:"):
                return ctx.install_fence()
            return ctx.quarantine(step.target)
        raise ValueError(f"unsupported step kind: {kind}")

    def execute(self, plan: StrategyPlan, ctx: Any) -> StrategyResult:  # noqa: ANN401
        done = failed = open_items = 0
        for step in plan.steps:
            try:
                outcome = self._apply(step, ctx)
                if inspect.isawaitable(outcome):
                    outcome.close()  # type: ignore[attr-defined]
                    raise _AsyncContextError("an asynchronous context: await execute_async")
                done += 1
                open_items += step.kind == "open_item"
            except _AsyncContextError:
                raise
            except Exception:
                failed += 1
        return self._result(plan, ctx, done, failed, open_items)

    async def execute_async(self, plan: StrategyPlan, ctx: Any) -> StrategyResult:  # noqa: ANN401
        done = failed = open_items = 0
        for step in plan.steps:
            try:
                outcome = self._apply(step, ctx)
                if inspect.isawaitable(outcome):
                    await outcome
                done += 1
                open_items += step.kind == "open_item"
            except Exception:
                failed += 1
        return self._result(plan, ctx, done, failed, open_items)

    def _result(
        self,
        plan: StrategyPlan,
        ctx: Any,  # noqa: ANN401
        done: int,
        failed: int,
        open_items: int,
    ) -> StrategyResult:
        redone = sum(1 for step in plan.steps if step.kind == "redo_task")
        return StrategyResult(
            self.name,
            plan.incident_id,
            done,
            failed,
            open_items,
            ctx.epoch,
            0,
            {"redo_steps": str(redone)},
        )


class AgentOnlyUndo(_Baseline):
    """B1: undo the root agent's own writes and effects from the onset; nothing downstream."""

    name = "B1"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        agent = _root_agent(view, incident)
        steps = _write_steps(view, minimum_seq=incident.onset_seq, agent=agent)
        steps += _effect_steps(view, minimum_seq=incident.onset_seq, agent=agent)
        return self._make(incident, steps)


class SnapshotRestore(_Baseline):
    """B2: put every record written since the onset back, and undo every effect since the onset.
    No rerun."""

    name = "B2"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        steps = _write_steps(view, minimum_seq=incident.onset_seq)
        steps += _effect_steps(view, minimum_seq=incident.onset_seq)
        return self._make(incident, steps)


class SnapshotRestoreRerun(_Baseline):
    """B3: B2, then rerun every task that started at or after the onset, whole, in original order,
    reading current state. The identified root task is not rerun: it is the fault, and rerunning
    it would write the fault again."""

    name = "B3"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        steps = _write_steps(view, minimum_seq=incident.onset_seq)
        steps += _effect_steps(view, minimum_seq=incident.onset_seq)
        roots = _root_tasks(view, incident)
        steps += _rerun_steps(view, _tasks_from(view, incident.onset_seq, exclude=roots))
        return self._make(incident, steps)


class QuarantineBranch(_Baseline):
    """B4: Airlock-style containment. Quarantine the root agent and fence C(X): reads of tainted
    versions are refused and tainted effects are held. Committed state is not repaired."""

    name = "B4"
    uses_closure = True

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        steps = _containment_steps(view, incident)
        return self._make(incident, steps)


class QuarantineRerun(_Baseline):
    """B5: B4, then repair what the branch did by rerunning, with no as-of reads: undo the root's
    write (the operator's fix of the identified fault), undo each task of C(X)'s own writes so
    that its rerun can write them again, cancel the held tainted effects (released ones are left,
    as Airlock leaves rollback to other mechanisms), and rerun every task of C(X), whole, in
    original order, reading current state."""

    name = "B5"
    uses_closure = True

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        damage = _damage(view, incident)
        steps = _containment_steps(view, incident, damage)
        roots = _root_tasks(view, incident)
        steps += _write_steps(view, minimum_seq=incident.onset_seq, tasks=roots)
        members = [m.ref.split(":", 1)[1] for m in damage if m.ref.startswith("task:")]
        tasks = sorted((t for t in members if t not in roots), key=lambda t: _first_seq(view, t))
        steps += _write_steps(view, minimum_seq=incident.onset_seq, tasks=tasks)
        effects = [m.ref for m in damage if m.ref.startswith("effect:")]
        steps += _effect_steps(view, minimum_seq=incident.onset_seq, refs=effects, cancel_only=True)
        steps += _rerun_steps(view, tasks)
        return self._make(incident, steps)


class SourceOnlyCancel(_Baseline):
    """B6: cancel the pending effects of the root task and nothing else."""

    name = "B6"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        steps = _effect_steps(
            view,
            minimum_seq=incident.onset_seq,
            tasks=_root_tasks(view, incident),
            cancel_only=True,
        )
        return self._make(incident, steps)


class TimeTravelRerun(_Baseline):
    """B7: a framework's checkpoint rewind and rerun (LangGraph time travel). The operator
    corrects the checkpointed state (the root's write is undone), then every task since the onset
    is replayed whole, with its own writes replaced and reading current external state. The
    framework's checkpoints do not cover the bank or the outbox, so effects are not touched."""

    name = "B7"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        roots = _root_tasks(view, incident)
        tasks = _tasks_from(view, incident.onset_seq, exclude=roots)
        steps = _write_steps(view, minimum_seq=incident.onset_seq, tasks=roots)
        steps += _write_steps(view, minimum_seq=incident.onset_seq, tasks=tasks)
        steps += _rerun_steps(view, tasks)
        return self._make(incident, steps)


class RandomRestore(_Baseline):
    """Negative control: among the records written since the onset, restore a random set as large
    as the damage set's record versions, to what they were at the onset. It may size itself by the
    damage set; it is a control for the metric, not a baseline. It must score clearly worse than
    Rippleback."""

    name = "NC"
    uses_closure = True

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        damage = _damage(view, incident)
        size = sum(1 for m in damage if m.ref.startswith("version:"))
        written = sorted(
            {
                str(_payload(e)["record_key"])
                for e in view.events_in_seq_order()
                if _field(e, "kind") == "write"
                and _payload(e).get("record_key")
                and _field(e, "seq", 0) >= incident.onset_seq
            }
        )
        rng = random.Random(f"{incident.incident_id}:negative-control")
        chosen = rng.sample(written, min(size, len(written)))
        steps = _write_steps(view, minimum_seq=incident.onset_seq, keys=chosen)
        return self._make(incident, steps)


def _containment_steps(
    view: LedgerView,
    incident: Incident,
    damage: Any = None,  # noqa: ANN401
) -> list[StepPlan]:
    damage = damage if damage is not None else _damage(view, incident)
    agent = _root_agent(view, incident)
    steps: list[StepPlan] = []
    if agent:
        steps.append(StepPlan("quarantine", agent, "suspend the root agent's tokens"))
    detail = f"fence C(X), {len(damage)} members; reads of tainted versions refused, effects held"
    steps.append(StepPlan("quarantine", f"incident:{incident.incident_id}", detail))
    return steps


B1 = AgentOnlyUndo
B2 = SnapshotRestore
B3 = SnapshotRestoreRerun
B4 = QuarantineBranch
B5 = QuarantineRerun
B6 = SourceOnlyCancel
B7 = TimeTravelRerun
NC = RandomRestore

REGISTRY: dict[str, type[_Baseline]] = {
    "B1": B1,
    "B2": B2,
    "B3": B3,
    "B4": B4,
    "B5": B5,
    "B6": B6,
    "B7": B7,
    "NC": NC,
}

__all__ = [
    "B1",
    "B2",
    "B3",
    "B4",
    "B5",
    "B6",
    "B7",
    "NC",
    "REGISTRY",
    "AgentOnlyUndo",
    "Incident",
    "LedgerView",
    "QuarantineBranch",
    "QuarantineRerun",
    "RandomRestore",
    "RepairContext",
    "SnapshotRestore",
    "SnapshotRestoreRerun",
    "SourceOnlyCancel",
    "StepPlan",
    "StrategyPlan",
    "StrategyResult",
    "TimeTravelRerun",
]
