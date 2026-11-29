"""The demo slice's event log: W01's in-memory ledger, plus the event rate for the health view.

Events are sealed by `rippleback.ledger` (W01) with the chain rule of decision D00-01, so the
slice's head hash and chain come from the same code as the real ledger. Each event is also parsed
for W06's closure once, when it is appended, so a damage-set preview never re-copies and re-parses
the whole log.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any

from rippleback.closure import LedgerEvent, MalformedEventError, parse_event
from rippleback.ledger import GENESIS_HASH, EventIn, InMemoryLedger, payload_hash

from ..clock import Clock, rfc3339

logger = logging.getLogger("rippleback.ops.slice")


def jcs_hash(value: object) -> str:
    """Lowercase hex SHA-256 of the RFC 8785 encoding of `value` (decision D00-02)."""
    return payload_hash(value)


class SliceLedger:
    """Append-only, in memory, one world's worth of events."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._ledger = InMemoryLedger()
        self._parsed: list[LedgerEvent] = []
        self._unparsed = 0
        self._recent: deque[float] = deque()

    def append(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        agent_id: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Seal and append one event; returns its `seq`, `ts` and `hash`."""
        ts = rfc3339(self._clock.now())
        event = EventIn(ts=ts, kind=kind, payload=payload, agent_id=agent_id, task_id=task_id)
        ref = self._ledger.append(event)
        body = {
            "seq": ref.seq,
            "ts": ts,
            "agent_id": agent_id,
            "task_id": task_id,
            "kind": kind,
            "payload": payload,
        }
        try:
            self._parsed.append(parse_event(body))
        except MalformedEventError:
            self._unparsed += 1
            logger.warning(
                "slice event %d (%s) is not readable by the closure engine", ref.seq, kind
            )
        now = time.monotonic()
        self._recent.append(now)
        while self._recent and now - self._recent[0] > 60.0:
            self._recent.popleft()
        return {"seq": ref.seq, "ts": ts, "hash": ref.hash}

    @property
    def head_seq(self) -> int:
        head = self._ledger.head
        return head.seq if head is not None else 0

    @property
    def head_hash(self) -> str:
        head = self._ledger.head
        return head.hash if head is not None else GENESIS_HASH

    def events(self) -> list[dict[str, object]]:
        return list(self._ledger.events())

    def closure_events(self) -> list[LedgerEvent]:
        """Every event as the closure engine reads it. Raises if one could not be parsed."""
        if self._unparsed:
            raise MalformedEventError(
                f"{self._unparsed} slice events are not readable by the closure engine"
            )
        return list(self._parsed)

    def events_per_second(self) -> float:
        now = time.monotonic()
        recent = sum(1 for moment in self._recent if now - moment <= 60.0)
        return round(recent / 60.0, 2)

    def verify(self) -> bool:
        """W01's chain verification over the whole log."""
        return self._ledger.verify_chain().valid
