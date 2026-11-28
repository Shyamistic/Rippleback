"""Small in-memory executor used until W08 supplies the real RepairContext."""

from __future__ import annotations

from dataclasses import dataclass, field

from baselines.strategies import StepPlan, StrategyPlan


@dataclass
class FakeRepairContext:
    records: dict[str, str] = field(default_factory=dict)
    effects: dict[str, str] = field(default_factory=dict)
    epoch: int = 1
    incident_id: str = "incident"
    events: list[tuple[str, str, str]] = field(default_factory=list)
    _keys: set[str] = field(default_factory=set)

    def _once(self, kind: str, target: str, detail: str = "") -> bool:
        key = f"{kind}:{target}"
        if key in self._keys:
            return False
        self._keys.add(key)
        self.events.append((kind, target, detail))
        return True

    def restore(self, version_ref: str) -> None:
        self._once("restore", version_ref)

    def tombstone(self, record_key: str) -> None:
        if self._once("tombstone", record_key):
            self.records.pop(record_key, None)

    def cancel_effect(self, effect_ref: str) -> None:
        if self._once("cancel_effect", effect_ref):
            self.effects[effect_ref] = "cancelled"

    def compensate_effect(self, effect_ref: str, mode: str) -> None:
        key = f"rb-comp:{self.incident_id}:{self.epoch}:{effect_ref}"
        if self._once("compensate_effect", key, mode):
            self.effects[effect_ref] = "compensated"

    def open_item(self, ref: str, why: str, proposed_action: str) -> None:
        self._once("open_item", ref, f"{why}:{proposed_action}")

    def apply(self, plan: StrategyPlan) -> None:
        """Apply a plan and make a second application a no-op."""
        for step in plan.steps:
            _apply_step(self, step)


def _apply_step(ctx: FakeRepairContext, step: StepPlan) -> None:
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
    else:
        raise ValueError(f"unsupported fake step: {step.kind}")


__all__ = ["FakeRepairContext"]
