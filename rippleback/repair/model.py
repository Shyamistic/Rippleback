"""Types shared by the repair planner, executor and verifier (contracts/strategy.md).

The strategy-facing dataclasses (`Incident`, `StepPlan`, `StrategyPlan`, `StrategyResult`) are the
ones the baselines use, so one scorer reads every strategy's plan the same way. The rest is what
repair adds: the redo specs of rule 7, per-step records the receipt is built from, and the keys of
decision D00-47.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from baselines.strategies import Incident, StepPlan, StrategyPlan, StrategyResult
from rippleback.closure import DamageSet, Footprint

__all__ = [
    "ApprovalInfo",
    "Incident",
    "RedoOutcome",
    "RedoSpec",
    "RepairError",
    "RepairPlan",
    "RepairResult",
    "StepPlan",
    "StepRecord",
    "StrategyPlan",
    "StrategyResult",
    "VerifyReport",
    "compensation_key",
    "repair_key",
    "task_id_of",
]


class RepairError(Exception):
    """A repair step cannot be done as planned. The step is logged `failed` and, where a human
    could still act, becomes an open item."""


def task_id_of(ref: str) -> str:
    """`t_pay1` from `task:t_pay1`."""
    return ref.split(":", 1)[1]


def repair_key(incident_id: str, epoch: int, original_task: str, k: int) -> str:
    """The idempotency key of the k-th effect a redone task submits (decision D00-47)."""
    return f"rb-repair:{incident_id}:{epoch}:{task_id_of(original_task)}:{k}"


def compensation_key(incident_id: str, epoch: int, effect: str) -> str:
    """The idempotency key of a compensation of an original effect (decision D00-47)."""
    return f"rb-comp:{incident_id}:{epoch}:{effect.split(':', 1)[1]}"


@dataclass(frozen=True, slots=True)
class RedoSpec:
    """One suffix redo: the original task and its first tainted input (rule 7)."""

    task: str
    from_seq: int


@dataclass(frozen=True, slots=True)
class RedoOutcome:
    """What a suffix redo did: the new task and the footprint of its suffix."""

    task: str
    redo_task: str
    footprint: Footprint


@dataclass(frozen=True, slots=True)
class ApprovalInfo:
    """A sealed `approval` event of the incident, as the strategy sees it."""

    approval_id: str
    decision: Literal["granted", "refused"]
    scope: Literal["plan", "open_item"]
    target: str | None
    approved_by: str
    damage_set_hash: str
    seq: int


@dataclass(frozen=True, slots=True)
class RepairPlan:
    """The damage-led plan: the strategy plan plus what the planner knew about each member."""

    strategy_plan: StrategyPlan
    damage: DamageSet
    damage_set_hash: str
    epoch: int
    members: Mapping[str, Any] = field(default_factory=dict)

    @property
    def steps(self) -> tuple[StepPlan, ...]:
        return self.strategy_plan.steps

    @property
    def needs_approval(self) -> bool:
        return any(step.needs_approval for step in self.steps)


@dataclass(slots=True)
class StepRecord:
    """One executed step with everything the receipt needs about it."""

    step: str
    target: str
    result: str
    seq: int
    detail: str = ""
    approved_by: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RepairResult:
    """The outcome of `execute`: the strategy result and the step records behind it."""

    strategy: StrategyResult
    steps: tuple[StepRecord, ...]
    damage: DamageSet
    epoch: int
    first_seq: int
    last_seq: int
    noop: bool = False
    r5_rounds: int = 0


@dataclass(frozen=True, slots=True)
class VerifyReport:
    """The result of `verify`: each check by name, true when it holds."""

    checks: Mapping[str, bool]
    details: Mapping[str, str]

    @property
    def ok(self) -> bool:
        return all(self.checks.values())
