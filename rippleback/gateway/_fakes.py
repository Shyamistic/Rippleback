"""Fakes for the gateway's dependencies that have not landed yet (RULES.md section 8.3).

Used by the gateway's tests, by sim mode, and by the development container until W01 (ledger) is
merged. Each fake implements the same interface as the real component.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


class ManualClock:
    """A clock that moves only when told to."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 12, 9, 9, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)
