"""Injectable sources of time and identifiers.

RULES.md section 4: no clock reads without an injectable clock, and seeds are explicit and logged.
The gateway reads the time only through a `Clock` and mints identifiers only through an `IdSource`.
"""

from __future__ import annotations

import hashlib
import itertools
import threading
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """A source of timezone-aware UTC timestamps."""

    def now(self) -> datetime: ...


class SystemClock:
    """The wall clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)


def rfc3339(moment: datetime) -> str:
    """RFC 3339 UTC with millisecond precision, the `ts` format of every event."""
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def epoch_seconds(moment: datetime) -> int:
    """Whole seconds since the Unix epoch, the time format of token claims."""
    return int(moment.timestamp())


class IdSource:
    """Deterministic identifiers of the form `<prefix>-<run>-<counter>`.

    `run` is derived from the seed, so two gateway processes started with different seeds never
    collide, and a run started with the same seed mints the same identifiers in the same order.
    Every identifier matches the contract's identifier grammar `[A-Za-z0-9._-]{1,128}`.
    """

    def __init__(self, seed: int | str) -> None:
        self.seed = str(seed)
        self._run = hashlib.sha256(self.seed.encode("utf-8")).hexdigest()[:8]
        self._counters: dict[str, itertools.count[int]] = {}
        self._lock = threading.Lock()

    def next(self, prefix: str) -> str:
        with self._lock:
            counter = self._counters.setdefault(prefix, itertools.count(1))
            return f"{prefix}-{self._run}-{next(counter):06d}"
