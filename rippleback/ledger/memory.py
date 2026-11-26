"""Small in-memory ledger used by unit tests and simulation mode."""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from pathlib import Path
from threading import RLock
from typing import cast

from .hashing import GENESIS_HASH, seal_event
from .models import ChainReport, EventIn, EventMapping, EventRef
from .verification import verify_events


class InMemoryLedger:
    """A thread-safe single-writer ledger with the Postgres ledger's public methods."""

    def __init__(self) -> None:
        self._events: list[dict[str, object]] = []
        self._lock = RLock()

    def append(self, event: EventIn | EventMapping) -> EventRef:
        """Seal and append one event."""
        return self.append_many([event])[0]

    def append_many(self, events: Sequence[EventIn | EventMapping]) -> tuple[EventRef, ...]:
        """Seal a group in one critical section, analogous to one DB transaction."""
        if not events:
            return ()
        with self._lock:
            previous = self._events[-1]["hash"] if self._events else GENESIS_HASH
            if not isinstance(previous, str):
                raise RuntimeError("ledger head has an invalid hash")
            next_seq = len(self._events) + 1
            staged: list[dict[str, object]] = []
            refs: list[EventRef] = []
            for event in events:
                sealed = seal_event(event, next_seq, previous)
                staged.append(sealed)
                hash_value = sealed["hash"]
                if not isinstance(hash_value, str):
                    raise RuntimeError("sealing did not produce a hash")
                refs.append(EventRef(next_seq, hash_value))
                previous = hash_value
                next_seq += 1
            self._events.extend(staged)
            return tuple(refs)

    def events(self, from_seq: int = 1, to_seq: int | None = None) -> tuple[dict[str, object], ...]:
        """Return detached event copies in append order."""
        with self._lock:
            upper = to_seq if to_seq is not None else len(self._events)
            selected: list[dict[str, object]] = []
            for event in self._events:
                sequence = cast(int, event["seq"])
                if from_seq <= sequence <= upper:
                    selected.append(deepcopy(event))
            return tuple(selected)

    def get_event(self, seq: int) -> dict[str, object] | None:
        """Return one detached event, if present."""
        with self._lock:
            for event in self._events:
                if event.get("seq") == seq:
                    return deepcopy(event)
        return None

    def verify_chain(self, from_seq: int = 1, to_seq: int | None = None) -> ChainReport:
        """Verify the requested range against the stored bytes."""
        with self._lock:
            return verify_events(self._events, from_seq, to_seq)

    @property
    def head(self) -> EventRef | None:
        """Return the current head reference without exposing mutable event data."""
        with self._lock:
            if not self._events:
                return None
            event = self._events[-1]
            return EventRef(cast(int, event["seq"]), str(event["hash"]))

    def export_bundle(self, incident_id: str, destination: Path | str | None = None) -> Path:
        """Export the event-log portion of a bundle for offline callers."""
        from .export import write_event_bundle

        events = self.events()
        created_at = None if not events else str(events[-1]["ts"])
        return write_event_bundle(events, incident_id, destination, created_at=created_at)

    def __len__(self) -> int:
        return len(self._events)
