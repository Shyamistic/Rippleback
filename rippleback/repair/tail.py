"""An incremental index over the ledger for the incident reads (R15).

The incident reads used to answer from the whole ledger on every call: an incident the repair
service had not seen was looked up by reading every event, and every alert lookup re-read the
last 4,000. At 9,200 events on the public stack that took seconds, on the gateway's own loop.

`LedgerTail` reads each event once, as the ledger grows: the alert events (newest 4,000 kept),
the last fence install and the extension roots of each incident. A call costs what was appended
since the previous call. Events at or below the reset floor are never read: a reset hides them.
The ledger itself is not touched.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from typing import Any, Final

import anyio

CHUNK: Final = 500
ALERT_CAP: Final = 4000


class LedgerTail:
    def __init__(
        self,
        ledger: Any,  # noqa: ANN401  (a ledger with `head` and `events(from_seq, to_seq)`)
        floor: Callable[[], int] = lambda: 0,
        *,
        alert_cap: int = ALERT_CAP,
    ) -> None:
        self._ledger = ledger
        self._floor = floor
        self.scanned = 0
        self.alerts: deque[Any] = deque(maxlen=alert_cap)
        """Alert events, oldest first."""
        self._installs: dict[str, Any] = {}
        self._extensions: dict[str, list[str]] = {}

    def _take(self, event: Any) -> None:  # noqa: ANN401
        kind = event["kind"]
        if kind == "alert":
            self.alerts.append(event)
        elif kind == "fence":
            payload = event["payload"]
            if payload.get("operation") == "install":
                self._installs[str(payload["incident_id"])] = event
        elif kind == "repair_step":
            payload = event["payload"]
            if payload.get("step") == "extend":
                self._extensions.setdefault(str(payload["incident_id"]), []).append(
                    str(payload["target"])
                )

    def refresh(self, max_events: int | None = None) -> bool:
        """Read what was appended since the last call (at most `max_events`); True if caught up."""
        head = self._ledger.head
        last = head.seq if head else 0
        self.scanned = max(self.scanned, min(self._floor(), last))
        stop_at = last if max_events is None else min(last, self.scanned + max_events)
        position = self.scanned + 1
        while position <= stop_at:
            stop = min(stop_at, position + CHUNK - 1)
            for event in self._ledger.events(position, stop):
                self._take(event)
            position = stop + 1
        self.scanned = max(self.scanned, stop_at)
        return self.scanned >= last

    async def warm(self) -> None:
        """Catch up in chunks that let the event loop run between them."""
        while not self.refresh(CHUNK * 4):
            await anyio.sleep(0)

    def recent_alerts(self) -> list[Any]:
        """The alert events above the floor, newest first."""
        self.refresh()
        floor = self._floor()
        return [e for e in reversed(self.alerts) if int(e["seq"]) > floor]

    def extension_roots(self, incident_id: str) -> list[str]:
        """The targets of the incident's `extend` repair steps, sorted."""
        self.refresh()
        return sorted(self._extensions.get(incident_id, ()))

    def last_install(self, incident_id: str) -> Any | None:  # noqa: ANN401
        """The newest fence `install` event of an incident, or None."""
        self.refresh()
        return self._installs.get(incident_id)
