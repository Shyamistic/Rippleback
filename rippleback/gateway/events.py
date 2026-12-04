"""The ledger port and the events the gateway itself writes.

The ledger is W01's. The gateway codes against the interface of plan section 3.2,
`append(event) -> EventRef(seq, hash)`, plus `append_many(events)`, which appends one call's events
as one group in one transaction (contracts/tools.md section 8). Both methods take an event body as
a mapping (`ts`, `agent_id`, `task_id`, `kind`, `payload`, and `epoch` when it is not 0), which is
what W01's ledgers accept. Until W01 is merged the gateway runs on `_fakes.FakeLedger`.

Payload builders return the JSON payloads of contracts/events.schema.json. The tests validate every
builder's output against the schema.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol


class EventRefLike(Protocol):
    @property
    def seq(self) -> int: ...

    @property
    def hash(self) -> str: ...


class LedgerWriter(Protocol):
    """The subset of W01's ledger the gateway uses. W01's ledgers have all four members."""

    def append(self, event: Mapping[str, object]) -> EventRefLike: ...

    def append_many(self, events: Sequence[Mapping[str, object]]) -> Sequence[EventRefLike]: ...

    def events(
        self, from_seq: int = 1, to_seq: int | None = None
    ) -> Sequence[Mapping[str, object]]: ...

    @property
    def head(self) -> EventRefLike | None: ...


class DocumentStore(Protocol):
    """Content-addressed document storage (the `documents` table of plan section 3.3)."""

    def put(self, data: bytes, *, source: str) -> str:
        """Store the bytes and return their lowercase hex SHA-256."""
        ...


@dataclass(frozen=True, slots=True)
class PendingEvent:
    """An event body without its timestamp and chain fields."""

    kind: str
    payload: Mapping[str, Any]
    agent_id: str | None = None
    task_id: str | None = None
    epoch: int = 0

    def body(self, ts: str) -> dict[str, object]:
        body: dict[str, object] = {
            "ts": ts,
            "agent_id": self.agent_id,
            "task_id": self.task_id,
            "kind": self.kind,
            "payload": dict(self.payload),
        }
        if self.epoch:
            body["epoch"] = self.epoch
        return body


def _unique(refs: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(refs))


def tool_call(
    *,
    call_id: str,
    tool: str,
    args_hash: str,
    protocol_version: str,
    effect_class: str | None,
    read_only: bool,
    decision: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "call_id": call_id,
        "tool": tool,
        "args_hash": args_hash,
        "args_ref": None,
        "protocol_version": protocol_version,
        "read_only": read_only,
        "decision": decision,
    }
    if effect_class is not None:
        payload["effect_class"] = effect_class
    return payload


def tool_result(
    *,
    call_id: str,
    tool: str,
    status: Literal["ok", "error"],
    error_code: str | None,
    result_hash: str,
    derived_from: Iterable[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "call_id": call_id,
        "tool": tool,
        "status": status,
        "result_hash": result_hash,
        "result_ref": None,
        "derived_from": _unique(derived_from),
    }
    if error_code is not None:
        payload["error_code"] = error_code
    return payload


def read(
    *,
    primitive: str,
    versions: Iterable[str] = (),
    documents: Iterable[str] = (),
    claimed: str | None = None,
    queue: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"primitive": primitive, "versions": _unique(versions)}
    docs = _unique(documents)
    if docs:
        payload["documents"] = docs
    if claimed is not None:
        payload["claimed"] = claimed
    if queue is not None:
        payload["queue"] = queue
    return payload


def msg_deliver(*, message: str, task_id: str, agent_id: str) -> dict[str, Any]:
    return {"message": message, "to_task": f"task:{task_id}", "to_agent": agent_id}


def effect_submit(
    *, effect: str, kind: str, effect_class: str, idempotency_key: str, args_hash: str
) -> dict[str, Any]:
    return {
        "effect": effect,
        "kind": kind,
        "class": effect_class,
        "idempotency_key": idempotency_key,
        "args_hash": args_hash,
        "hold_until": None,
        "risk_flags": [],
    }


def effect_release(
    *, effect: str, outcome: Literal["executed", "failed", "cancelled"]
) -> dict[str, Any]:
    return {"effect": effect, "outcome": outcome, "external_ref": None}


def task_start(
    *,
    task_id: str,
    role: str,
    config_version: str,
    context_id: str,
    parent_message: str | None,
    redo_of: str | None,
    spec_hash: str | None,
    mode: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "task": f"task:{task_id}",
        "role": role,
        "config_version": config_version,
        "context_id": context_id,
        "parent_message": parent_message,
        "redo_of": redo_of,
    }
    if spec_hash is not None:
        payload["spec_hash"] = spec_hash
    if mode is not None:
        payload["mode"] = mode
    return payload


TaskStatus = Literal["ok", "error", "cancelled", "quarantined", "fenced"]


def task_end(*, task_id: str, status: TaskStatus, detail: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"task": f"task:{task_id}", "status": status}
    if detail:
        payload["detail"] = detail
    return payload


def config_change(
    *,
    config_version: str,
    agent_id: str,
    prompt_hash: str,
    model_id: str,
    tools_hash: str,
    temperature: float | None,
    changed_by: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "config_version": config_version,
        "agent_id": agent_id,
        "prompt_hash": prompt_hash,
        "model_id": model_id,
        "tools_hash": tools_hash,
        "changed_by": changed_by,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


ApprovalDecision = Literal["granted", "refused"]
ApprovalScope = Literal["plan", "open_item"]


def approval(
    *,
    approval_id: str,
    incident_id: str,
    decision: ApprovalDecision,
    scope: ApprovalScope,
    target: str | None,
    approved_by: str,
    damage_set_hash: str,
) -> dict[str, Any]:
    return {
        "approval_id": approval_id,
        "incident_id": incident_id,
        "decision": decision,
        "scope": scope,
        "target": target,
        "approved_by": approved_by,
        "damage_set_hash": damage_set_hash,
    }


BypassOutcome = Literal["unreachable", "refused", "denied", "rejected_token"]


def bypass_attempt(
    *, source: str, target: str, protocol: str, outcome: BypassOutcome, detail: str
) -> dict[str, Any]:
    return {
        "source": source or "unknown",
        "target": target or "unknown",
        "protocol": protocol,
        "outcome": outcome,
        "detail": detail,
    }
