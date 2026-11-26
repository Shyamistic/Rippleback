"""Typed values shared by the ledger implementations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

type JSONPayload = Mapping[str, object]
type EventMapping = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class EventIn:
    """An event body supplied to the append API, before chain fields are added."""

    ts: str
    kind: str
    payload: JSONPayload
    agent_id: str | None = None
    task_id: str | None = None
    epoch: int = 0
    payload_ref: str | None = None

    def to_body(self) -> dict[str, object]:
        """Return the wire body while omitting default optional chain-adjacent fields."""
        body: dict[str, object] = {
            "ts": self.ts,
            "agent_id": self.agent_id,
            "task_id": self.task_id,
            "kind": self.kind,
            "payload": dict(self.payload),
        }
        if self.epoch:
            body["epoch"] = self.epoch
        if self.payload_ref is not None:
            body["payload_ref"] = self.payload_ref
        return body


@dataclass(frozen=True, slots=True)
class EventRef:
    """The immutable reference returned after an event is committed."""

    seq: int
    hash: str


@dataclass(frozen=True, slots=True)
class ChainError:
    """One independently reportable chain verification failure."""

    code: str
    message: str
    seq: int | None = None


@dataclass(frozen=True, slots=True)
class ChainReport:
    """Result of verifying a contiguous inclusive event range."""

    valid: bool
    from_seq: int
    to_seq: int
    events_checked: int
    head_hash: str | None
    errors: tuple[ChainError, ...] = ()

    @property
    def ok(self) -> bool:
        """Alias used by callers that treat verification as a predicate."""
        return self.valid

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible report for the CLI and operator tooling."""
        return {
            "valid": self.valid,
            "from_seq": self.from_seq,
            "to_seq": self.to_seq,
            "events_checked": self.events_checked,
            "head_hash": self.head_hash,
            "errors": [
                {"code": error.code, "message": error.message, "seq": error.seq}
                for error in self.errors
            ],
        }
