"""Fail closed at release: an effect the ledger never heard of is not released (D00-68).

The gateway is the only writer of events (A4), and an effect reaches the outbox before the gateway
appends its `effect_submit`. A call that is cut short between the two, or a crash there, leaves a
held effect that the closure, the fence and the receipt cannot see. Such an effect would be paid
when its hold window ends. `Unrecorded` finds them, from the ledger, so a release can refuse them
and say so with an alert. Used under the commit lock, where no call is half done.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rippleback.gateway.events import PendingEvent


class Unrecorded:
    """The effect references the ledger holds an `effect_submit` for, read as the ledger grows."""

    def __init__(self, ledger: Any) -> None:  # noqa: ANN401  (a ledger with `events(from_seq)`)
        self._ledger = ledger
        self._next = 1
        self._submitted: set[str] = set()
        self._alerted: set[str] = set()
        self._count = 0

    def recorded(self, effect_id: str) -> bool:
        for event in self._ledger.events(self._next):
            if event["kind"] == "effect_submit":
                self._submitted.add(str(event["payload"]["effect"]))
            self._next = int(event["seq"]) + 1
        return f"effect:{effect_id}" in self._submitted

    def refused(self, effect_ids: Iterable[str]) -> list[str]:
        return [effect_id for effect_id in effect_ids if not self.recorded(effect_id)]

    def alerts(self, effect_ids: Iterable[str]) -> list[PendingEvent]:
        """One alert per effect, the first time it is refused."""
        out: list[PendingEvent] = []
        for effect_id in effect_ids:
            if effect_id in self._alerted:
                continue
            self._alerted.add(effect_id)
            self._count += 1
            out.append(
                PendingEvent(
                    "alert",
                    {
                        "alert_id": f"alert-unrecorded-{self._count:06d}",
                        "incident_id": None,
                        "signals": [
                            {
                                "detector": "gateway.unrecorded_effect",
                                "strength": "hard",
                                "detail": f"effect {effect_id} is held in the outbox and has no "
                                "effect_submit event in the ledger; it is not released",
                                "subject": f"effect:{effect_id}",
                            }
                        ],
                        "action": "none",
                        "root_candidates": [],
                    },
                )
            )
        return out
