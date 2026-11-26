"""Injectable clocks used by effect services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    """Source of UTC time for code that needs deterministic tests."""

    def now(self) -> datetime:
        """Return an aware UTC timestamp."""


@dataclass(frozen=True)
class SystemClock:
    """Production clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass
class ManualClock:
    """A clock that advances only when a test or caller asks it to."""

    current: datetime

    def __post_init__(self) -> None:
        self.current = as_utc(self.current)

    def now(self) -> datetime:
        return self.current

    def advance(self, duration: timedelta) -> datetime:
        if duration < timedelta(0):
            raise ValueError("duration must not be negative")
        self.current += duration
        return self.current


def as_utc(value: datetime) -> datetime:
    """Normalise an aware timestamp to UTC and reject ambiguous naive values."""

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("effect timestamps must be timezone-aware")
    return value.astimezone(UTC)


def format_timestamp(value: datetime) -> str:
    """Encode an aware timestamp in the UTC form used by the effect logs."""

    return as_utc(value).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: str) -> datetime:
    """Decode an RFC 3339 UTC timestamp emitted by this package."""

    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return as_utc(parsed)
