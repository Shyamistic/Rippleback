"""B1 and B2 reference strategies, implemented without closure access."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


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


def _payload(event: Any) -> dict[str, Any]:  # noqa: ANN401
    return event.get("payload", {}) if isinstance(event, dict) else getattr(event, "payload", {})


def _field(event: Any, name: str, default: Any = None) -> Any:  # noqa: ANN401
    return event.get(name, default) if isinstance(event, dict) else getattr(event, name, default)


def _prior_version(view: LedgerView, version: Any) -> str | None:  # noqa: ANN401
    versions = list(view.versions_of(version.record_key))
    prior = [v for v in versions if v.version != version.version and v.epoch <= version.epoch]
    prior.sort(key=lambda v: (v.writer_event_seq is not None, v.writer_event_seq or -1))
    return prior[-1].version if prior else None


def _write_steps(view: LedgerView, *, minimum_seq: int, agent: str | None) -> list[StepPlan]:
    steps: list[StepPlan] = []
    seen: set[str] = set()
    for event in view.events_in_seq_order():
        seq = _field(event, "seq", 0)
        if seq < minimum_seq or _field(event, "kind") != "write":
            continue
        if agent is not None and _field(event, "agent_id") != agent:
            continue
        p = _payload(event)
        ref, key = p.get("version"), p.get("record_key")
        if not ref or not key or key in seen:
            continue
        seen.add(key)
        version = view.version(ref)
        if version is None:
            continue
        prior = _prior_version(view, version)
        steps.append(StepPlan("restore", prior) if prior else StepPlan("tombstone", key))
    return steps


def _effect_steps(view: LedgerView, *, minimum_seq: int, agent: str | None) -> list[StepPlan]:
    steps: list[StepPlan] = []
    for event in view.events_in_seq_order():
        if _field(event, "seq", 0) < minimum_seq or _field(event, "kind") != "effect_submit":
            continue
        if agent is not None and _field(event, "agent_id") != agent:
            continue
        p = _payload(event)
        effect, effect_class = p.get("effect"), p.get("class", "")
        if not effect:
            continue
        if p.get("hold_until"):
            steps.append(StepPlan("cancel_effect", effect))
        elif effect_class in {"reversible", "compensable"}:
            steps.append(StepPlan("compensate_effect", effect))
        else:
            steps.append(StepPlan("open_item", effect, "released irreversible effect"))
    return steps


class _Baseline:
    uses_closure = False
    name = ""

    def _plan(
        self, incident: Incident, view: LedgerView, *, agent: str | None, minimum_seq: int
    ) -> StrategyPlan:
        steps = _write_steps(view, minimum_seq=minimum_seq, agent=agent)
        steps.extend(_effect_steps(view, minimum_seq=minimum_seq, agent=agent))
        touched = frozenset(step.target for step in steps)
        counts = {
            "restore": 0,
            "tombstone": 0,
            "cancel_effect": 0,
            "compensate_effect": 0,
            "open_item": 0,
        }
        for step in steps:
            counts[step.kind] = counts.get(step.kind, 0) + 1
        return StrategyPlan(self.name, incident.incident_id, tuple(steps), touched, counts)

    def execute(self, plan: StrategyPlan, ctx: RepairContext) -> StrategyResult:
        done = failed = open_items = 0
        for step in plan.steps:
            try:
                if step.kind == "restore":
                    ctx.restore(step.target)
                elif step.kind == "tombstone":
                    ctx.tombstone(step.target)
                elif step.kind == "cancel_effect":
                    ctx.cancel_effect(step.target)
                elif step.kind == "compensate_effect":
                    ctx.compensate_effect(step.target, "baseline")
                elif step.kind == "open_item":
                    ctx.open_item(step.target, step.detail, "manual correction")
                    open_items += 1
                done += 1
            except Exception:
                failed += 1
        return StrategyResult(
            self.name, plan.incident_id, done, failed, open_items, ctx.epoch, 0, {}
        )


class AgentOnlyUndo(_Baseline):
    name = "B1"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        root = view.task(incident.roots[0])
        agent = _field(root, "agent_id")
        return self._plan(incident, view, agent=agent, minimum_seq=incident.onset_seq)


class SnapshotRestore(_Baseline):
    name = "B2"

    def plan(self, incident: Incident, view: LedgerView) -> StrategyPlan:
        return self._plan(incident, view, agent=None, minimum_seq=incident.onset_seq)


B1 = AgentOnlyUndo
B2 = SnapshotRestore

__all__ = [
    "B1",
    "B2",
    "AgentOnlyUndo",
    "Incident",
    "LedgerView",
    "RepairContext",
    "StepPlan",
    "StrategyPlan",
    "StrategyResult",
]
