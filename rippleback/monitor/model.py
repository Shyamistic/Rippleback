"""The monitor's own types: observations, alerts and root candidates (plan section 3.2).

Signals are the gateway's `Signal` (rippleback.gateway.policy), whose payload is already the shape
of an `alert` event's `signals` item, so a detector's output goes into the ledger unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, Protocol, TypeGuard

from rippleback.gateway.policy import CallView, ResultView, Signal, Strength

OBJ_REF: Final = re.compile(
    r"^(version|document|message|effect|task|config|queue_item):[A-Za-z0-9._-]{1,128}$"
)
"""The `obj_ref` grammar of contracts/events.schema.json."""


def is_ref(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and OBJ_REF.match(value) is not None


class AlertAction(StrEnum):
    """The containment an alert asked for (the `action` enum of the `alert` event)."""

    NONE = "none"
    HOLD = "hold"
    QUARANTINE = "quarantine"


@dataclass(frozen=True, slots=True)
class Observation:
    """One call as a detector sees it: before it runs (`result` is None) or after."""

    call: CallView
    result: ResultView | None = None

    @property
    def is_pre(self) -> bool:
        return self.result is None

    @property
    def is_output(self) -> bool:
        """A call that changes state. Fusion holds outputs; reads are only flagged."""
        return not self.call.read_only


class Detector(Protocol):
    def observe(self, event: Observation) -> list[Signal]: ...


@dataclass(frozen=True, slots=True)
class RootCandidate:
    """A proposed root for the closure. `auto` marks a candidate that may be selected without an
    operator, because it carries a hard signal, a scanner hit or a configuration change (3.5)."""

    ref: str
    score: float
    basis: str
    auto: bool = False

    def to_payload(self) -> dict[str, Any]:
        return {"ref": self.ref, "score": round(self.score, 4), "basis": self.basis}


@dataclass(frozen=True, slots=True)
class Alert:
    """One monitor alert; `to_payload()` is the `alert` event payload."""

    alert_id: str
    agent_id: str
    task_id: str
    tool: str
    signals: tuple[Signal, ...]
    action: AlertAction
    incident_id: str | None = None
    root_candidates: tuple[RootCandidate, ...] = ()

    def to_payload(self) -> dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "incident_id": self.incident_id,
            "signals": [signal.to_payload() for signal in self.signals],
            "action": self.action.value,
            "root_candidates": [candidate.to_payload() for candidate in self.root_candidates],
        }


def hard(detector: str, detail: str, subject: str | None = None) -> Signal:
    return Signal(detector, Strength.HARD, detail[:500], subject if is_ref(subject) else None)


def soft(detector: str, detail: str, subject: str | None = None) -> Signal:
    return Signal(detector, Strength.SOFT, detail[:500], subject if is_ref(subject) else None)
