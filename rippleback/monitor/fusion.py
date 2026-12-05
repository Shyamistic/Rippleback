"""Signal fusion: the two-signal policy (plan sections 3.5 and 3.6).

- any hard signal (hard rule, canary): quarantine the agent and open an incident;
- soft signals from two independent detectors: quarantine;
- one soft signal (or several from one detector): hold that one action.

Independence is by detector: two scanner carriers in one document are one detector's view. A read
is not an action, so on a read soft signals only flag the object (`none`); hard signals still
quarantine, because a canary read is itself the fault.
"""

from __future__ import annotations

from collections.abc import Iterable

from rippleback.gateway.policy import Signal, Strength

from .general import ADVISORY
from .model import AlertAction


class Fusion:
    def decide(self, signals: Iterable[Signal], *, output: bool = True) -> AlertAction:
        found = list(signals)
        if not found:
            return AlertAction.NONE
        if all(signal.detector in ADVISORY for signal in found):
            return AlertAction.NONE  # recorded as an alert, nothing held
        if any(signal.strength is Strength.HARD for signal in found):
            return AlertAction.QUARANTINE
        if len({signal.detector for signal in found}) >= 2:
            return AlertAction.QUARANTINE
        return AlertAction.HOLD if output else AlertAction.NONE
