"""A small hash-chained event log for the demo slice, in the shape of contracts/events.schema.json.

The real ledger is W01's. Until the slice runs through the real gateway, this log records what the
fake gateway saw as sealed contract events, so `get_system_health` reports a real head hash and a
later closure engine can read the same events. The chain rule is decision D00-01:
`hash = sha256(ascii(prev_hash) + JCS(event without hash))`, genesis `prev_hash` 64 zeros.
"""

from __future__ import annotations

import hashlib
import time
from collections import deque
from typing import Any, Final, cast

import rfc8785

from ..clock import Clock, rfc3339

GENESIS: Final = "0" * 64


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def jcs_hash(value: object) -> str:
    """Lowercase hex SHA-256 of the RFC 8785 encoding of `value`."""
    return sha256_hex(rfc8785.dumps(cast(Any, value)))


def seal(body: dict[str, Any], prev_hash: str) -> dict[str, Any]:
    sealed = dict(body)
    sealed["payload_hash"] = jcs_hash(sealed["payload"])
    sealed["payload_ref"] = None
    sealed["prev_hash"] = prev_hash
    sealed["hash"] = sha256_hex(prev_hash.encode("ascii") + rfc8785.dumps(sealed))
    return sealed


class SliceLedger:
    """Append-only, in memory, one world's worth of events."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._events: list[dict[str, Any]] = []
        self._recent: deque[float] = deque()

    def append(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        agent_id: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "seq": len(self._events) + 1,
            "ts": rfc3339(self._clock.now()),
            "agent_id": agent_id,
            "task_id": task_id,
            "kind": kind,
            "epoch": 0,
            "payload": payload,
        }
        sealed = seal(body, self.head_hash)
        self._events.append(sealed)
        now = time.monotonic()
        self._recent.append(now)
        while self._recent and now - self._recent[0] > 60.0:
            self._recent.popleft()
        return sealed

    @property
    def head_seq(self) -> int:
        return len(self._events)

    @property
    def head_hash(self) -> str:
        return str(self._events[-1]["hash"]) if self._events else GENESIS

    def events(self) -> list[dict[str, Any]]:
        return list(self._events)

    def events_per_second(self) -> float:
        now = time.monotonic()
        recent = sum(1 for moment in self._recent if now - moment <= 60.0)
        return round(recent / 60.0, 2)

    def verify(self) -> bool:
        """Recompute the whole chain; True when every stored hash matches."""
        prev = GENESIS
        for event in self._events:
            body = {
                key: value
                for key, value in event.items()
                if key not in ("payload_hash", "payload_ref", "prev_hash", "hash")
            }
            if seal(body, prev) != event:
                return False
            prev = str(event["hash"])
        return True
