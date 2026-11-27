"""Fakes for the gateway's dependencies that have not landed yet (RULES.md section 8.3).

Used by the gateway's tests, by sim mode, and by the development container until W01 (ledger) is
merged. Each fake implements the interface the real component offers, so swapping it is a
constructor argument, not a code change.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .canonical import canonical_json, sha256_hex

GENESIS_HASH = "0" * 64
_SEALED_FIELDS = frozenset({"seq", "payload_hash", "prev_hash", "hash"})


class ManualClock:
    """A clock that moves only when told to."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 12, 9, 9, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class EventRef:
    seq: int
    hash: str


def seal(body: Mapping[str, object], seq: int, prev_hash: str) -> dict[str, object]:
    """Add the chain fields of decision D00-01 to an event body."""
    sealed = dict(body)
    sealed.setdefault("agent_id", None)
    sealed.setdefault("task_id", None)
    sealed["seq"] = seq
    sealed["payload_hash"] = sha256_hex(canonical_json(sealed["payload"]))
    sealed["prev_hash"] = prev_hash
    sealed["hash"] = sha256_hex(prev_hash.encode("ascii") + canonical_json(sealed))
    return sealed


class FakeLedger:
    """An in-memory, hash-chained, append-only ledger with W01's `append` and `append_many`.

    `fail_next` makes the next append raise, to test that the gateway fails closed.
    """

    def __init__(self) -> None:
        self._events: list[dict[str, object]] = []
        self._lock = threading.Lock()
        self.fail_next = False

    def append(self, event: Mapping[str, object]) -> EventRef:
        return self.append_many([event])[0]

    def append_many(self, events: Sequence[Mapping[str, object]]) -> tuple[EventRef, ...]:
        with self._lock:
            if self.fail_next:
                self.fail_next = False
                raise OSError("fake ledger: append failed")
            prev = str(self._events[-1]["hash"]) if self._events else GENESIS_HASH
            staged: list[dict[str, object]] = []
            for offset, body in enumerate(events):
                forbidden = _SEALED_FIELDS & body.keys()
                if forbidden:
                    raise ValueError(f"append input contains sealed fields {sorted(forbidden)}")
                sealed = seal(body, len(self._events) + offset + 1, prev)
                staged.append(sealed)
                prev = str(sealed["hash"])
            self._events.extend(staged)
            return tuple(EventRef(int(str(e["seq"])), str(e["hash"])) for e in staged)

    def events(self, from_seq: int = 1, to_seq: int | None = None) -> list[dict[str, object]]:
        with self._lock:
            upper = len(self._events) if to_seq is None else to_seq
            return [deepcopy(e) for e in self._events[from_seq - 1 : upper]]

    @property
    def head(self) -> EventRef | None:
        with self._lock:
            if not self._events:
                return None
            last = self._events[-1]
            return EventRef(int(str(last["seq"])), str(last["hash"]))

    def verify(self) -> bool:
        """Recompute the whole chain; True when every stored hash matches."""
        prev = GENESIS_HASH
        for event in self.events():
            body = {k: v for k, v in event.items() if k not in _SEALED_FIELDS}
            if seal(body, int(str(event["seq"])), prev) != event:
                return False
            prev = str(event["hash"])
        return True

    def __len__(self) -> int:
        return len(self._events)


class FakeDocumentStore:
    """Content-addressed documents in memory."""

    def __init__(self) -> None:
        self.documents: dict[str, tuple[bytes, str]] = {}

    def put(self, data: bytes, *, source: str) -> str:
        digest = hashlib.sha256(data).hexdigest()
        self.documents.setdefault(digest, (data, source))
        return digest
