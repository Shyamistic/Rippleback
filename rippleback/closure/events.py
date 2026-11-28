"""Typed event bodies and the input/output split of contracts/closure_spec.md section 2.

`parse_event` turns one event body (`events.schema.json#/$defs/event_body`, chain fields allowed
and ignored) into a frozen `LedgerEvent`. `task_input` and `task_output` extract exactly what the
closure needs from the nine kinds that are inputs or outputs; every other kind maps to `None`.
Validation covers the fields the closure reads, not the whole schema: the contract tests validate
fixtures against the schema, and the ledger validates what it seals.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, cast, get_args

from rippleback.closure.refs import (
    InvalidRefError,
    ObjRef,
    RefKind,
    check_id,
    check_ref,
    config_ref,
)

type JsonValue = bool | int | float | str | tuple[JsonValue, ...] | Mapping[str, JsonValue] | None

EventKind = Literal[
    "task_start",
    "task_end",
    "tool_call",
    "tool_result",
    "read",
    "predicate_read",
    "write",
    "msg_send",
    "msg_deliver",
    "effect_submit",
    "effect_release",
    "effect_compensate",
    "spawn",
    "alert",
    "fence",
    "repair_step",
    "bypass_attempt",
    "config_change",
    "approval",
]
InputKind = Literal["task_start", "read", "predicate_read", "msg_deliver", "tool_result"]
OutputKind = Literal["write", "msg_send", "effect_submit", "spawn"]
ReadPrimitive = Literal["key_lookup", "queue_claim", "doc_get", "memory_get"]
WriteOp = Literal["create", "update", "delete"]

EVENT_KINDS: Final[frozenset[str]] = frozenset(get_args(EventKind))
INPUT_KINDS: Final[frozenset[str]] = frozenset(get_args(InputKind))
OUTPUT_KINDS: Final[frozenset[str]] = frozenset(get_args(OutputKind))
_PRIMITIVES: Final[frozenset[str]] = frozenset(get_args(ReadPrimitive))
_WRITE_OPS: Final[frozenset[str]] = frozenset(get_args(WriteOp))


class MalformedEventError(ValueError):
    """An event body lacks a field the closure needs, or a field has the wrong type."""


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    """One event body. `payload` is a read-only deep copy of the JSON payload."""

    seq: int
    ts: str
    kind: EventKind
    agent_id: str | None
    task_id: str | None
    epoch: int
    payload: Mapping[str, JsonValue]


@dataclass(frozen=True, slots=True)
class TaskInput:
    """An input event of a task (closure_spec.md section 4).

    `refs` are the references whose membership in the damage set taints this input directly:
    `versions` of a key lookup or memory read, `documents` and `versions` of a document read, the
    single `claimed` item of a queue claim (Proposition 2), the `message` of a delivery, the
    `derived_from` list of a tool result, `config:<config_version>` of a task start, and the
    `result_versions` of a predicate read (rule R4 case a). `phantom` is true for a predicate read
    whose predicate refers to a mutable field, which is the condition of rule R4 case b.
    """

    seq: int
    task_id: str
    kind: InputKind
    refs: tuple[ObjRef, ...]
    primitive: ReadPrimitive | None = None
    table: str | None = None
    phantom: bool = False

    @property
    def is_queue_claim(self) -> bool:
        return self.primitive == "queue_claim"


@dataclass(frozen=True, slots=True)
class TaskOutput:
    """An output event of a task and the object it produces (rule R3).

    For a `write`, `base_version` and `restored_from` feed the base-version edge of rule R3(c):
    an epoch-0 write inherits from its base, a repair restore (epoch 1 and above) copies
    `restored_from`, and a repair tombstone has `restored_from` set to `None`.
    """

    seq: int
    task_id: str
    kind: OutputKind
    product: ObjRef
    table: str | None = None
    record_key: str | None = None
    op: WriteOp | None = None
    base_version: ObjRef | None = None
    restored_from: ObjRef | None = None
    epoch: int = 0


def freeze_json(value: object, where: str = "payload") -> JsonValue:
    """Deep-copy a parsed JSON value into tuples and read-only mappings."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, list | tuple):
        return tuple(freeze_json(item, where) for item in value)
    if isinstance(value, Mapping):
        frozen: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MalformedEventError(f"{where}: object key {key!r} is not a string")
            frozen[key] = freeze_json(item, f"{where}.{key}")
        return MappingProxyType(frozen)
    raise MalformedEventError(f"{where}: {type(value).__name__} is not a JSON value")


def parse_event(body: Mapping[str, object]) -> LedgerEvent:
    """Parse one event body. Chain fields (`payload_hash`, `prev_hash`, `hash`) are ignored."""
    seq = body.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise MalformedEventError(f"event seq must be an integer >= 1, got {seq!r}")
    kind = body.get("kind")
    if kind not in EVENT_KINDS:
        raise MalformedEventError(f"event {seq}: unknown kind {kind!r}")
    ts = body.get("ts")
    if not isinstance(ts, str):
        raise MalformedEventError(f"event {seq}: ts must be a string")
    epoch = body.get("epoch", 0)
    if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 0:
        raise MalformedEventError(f"event {seq}: epoch must be an integer >= 0")
    payload = freeze_json(body.get("payload"), f"event {seq} payload")
    if not isinstance(payload, Mapping):
        raise MalformedEventError(f"event {seq}: payload must be an object")
    return LedgerEvent(
        seq=seq,
        ts=ts,
        kind=cast(EventKind, kind),
        agent_id=_optional_id(body.get("agent_id"), seq, "agent_id"),
        task_id=_optional_id(body.get("task_id"), seq, "task_id"),
        epoch=epoch,
        payload=payload,
    )


def task_input(event: LedgerEvent) -> TaskInput | None:
    """The input this event is for the closure, or `None` if it is not an input."""
    p, seq = event.payload, event.seq
    if event.kind == "task_start":
        task_id = _task_of(event, _ref(p, "task", seq, "task"))
        cfg = config_ref(_id(p, "config_version", seq))
        return TaskInput(seq, task_id, "task_start", (cfg,))
    if event.kind == "read":
        primitive = p.get("primitive")
        if primitive not in _PRIMITIVES:
            raise MalformedEventError(f"event {seq}: unknown read primitive {primitive!r}")
        versions = _refs(p, "versions", seq, "version")
        refs: tuple[ObjRef, ...]
        if primitive == "queue_claim":
            refs = (_ref(p, "claimed", seq),)
        elif primitive == "doc_get":
            refs = _refs(p, "documents", seq, None, required=False) + versions
        else:
            refs = versions
        task_id = _task_of(event, None)
        return TaskInput(seq, task_id, "read", refs, primitive=cast(ReadPrimitive, primitive))
    if event.kind == "predicate_read":
        table = _str(p, "table", seq)
        predicate = p.get("predicate")
        if not isinstance(predicate, Mapping):
            raise MalformedEventError(f"event {seq}: predicate must be an object")
        fields = set(_strs(predicate, "fields", seq))
        mutable = set(_strs(p, "mutable_fields", seq))
        results = _refs(p, "result_versions", seq, "version")
        task_id = _task_of(event, None)
        return TaskInput(
            seq, task_id, "predicate_read", results, table=table, phantom=bool(fields & mutable)
        )
    if event.kind == "msg_deliver":
        task_id = _task_of(event, _ref(p, "to_task", seq, "task"))
        return TaskInput(seq, task_id, "msg_deliver", (_ref(p, "message", seq, "message"),))
    if event.kind == "tool_result":
        task_id = _task_of(event, None)
        return TaskInput(seq, task_id, "tool_result", _refs(p, "derived_from", seq, None))
    return None


def task_output(event: LedgerEvent) -> TaskOutput | None:
    """The output this event is for the closure, or `None` if it is not an output."""
    p, seq = event.payload, event.seq
    if event.kind == "write":
        op = p.get("op")
        if op not in _WRITE_OPS:
            raise MalformedEventError(f"event {seq}: unknown write op {op!r}")
        base = p.get("base_version")
        restored = p.get("restored_from")
        return TaskOutput(
            seq,
            _task_of(event, None),
            "write",
            _ref(p, "version", seq, "version"),
            table=_str(p, "table", seq),
            record_key=_str(p, "record_key", seq),
            op=cast(WriteOp, op),
            base_version=None if base is None else _ref(p, "base_version", seq, "version"),
            restored_from=None if restored is None else _ref(p, "restored_from", seq, "version"),
            epoch=event.epoch,
        )
    if event.kind == "msg_send":
        return TaskOutput(
            seq, _task_of(event, None), "msg_send", _ref(p, "message", seq, "message")
        )
    if event.kind == "effect_submit":
        return TaskOutput(
            seq, _task_of(event, None), "effect_submit", _ref(p, "effect", seq, "effect")
        )
    if event.kind == "spawn":
        return TaskOutput(seq, _task_of(event, None), "spawn", _ref(p, "child_task", seq, "task"))
    return None


# --- field accessors -------------------------------------------------------------------------


def _optional_id(value: object, seq: int, name: str) -> str | None:
    if value is None:
        return None
    try:
        return check_id(value)
    except InvalidRefError as exc:
        raise MalformedEventError(f"event {seq}: {name}: {exc}") from exc


def _task_of(event: LedgerEvent, payload_task: ObjRef | None) -> str:
    """The task an input or output belongs to: the payload's task reference if the kind has
    one (`task_start.task`, `msg_deliver.to_task`), which must then agree with `task_id`."""
    if payload_task is not None:
        from_payload = payload_task.split(":", 1)[1]
        if event.task_id is not None and event.task_id != from_payload:
            raise MalformedEventError(
                f"event {event.seq}: task_id {event.task_id!r} disagrees with {payload_task!r}"
            )
        return from_payload
    if event.task_id is None:
        raise MalformedEventError(f"event {event.seq}: a {event.kind} event must name its task")
    return event.task_id


def _str(p: Mapping[str, JsonValue], key: str, seq: int) -> str:
    value = p.get(key)
    if not isinstance(value, str) or not value:
        raise MalformedEventError(f"event {seq}: {key} must be a non-empty string")
    return value


def _id(p: Mapping[str, JsonValue], key: str, seq: int) -> str:
    try:
        return check_id(p.get(key))
    except InvalidRefError as exc:
        raise MalformedEventError(f"event {seq}: {key}: {exc}") from exc


def _ref(p: Mapping[str, JsonValue], key: str, seq: int, kind: RefKind | None = None) -> ObjRef:
    try:
        return check_ref(p.get(key), kind)
    except InvalidRefError as exc:
        raise MalformedEventError(f"event {seq}: {key}: {exc}") from exc


def _strs(p: Mapping[str, JsonValue], key: str, seq: int) -> tuple[str, ...]:
    value = p.get(key)
    if not isinstance(value, tuple) or not all(isinstance(item, str) for item in value):
        raise MalformedEventError(f"event {seq}: {key} must be a list of strings")
    return cast(tuple[str, ...], value)


def _refs(
    p: Mapping[str, JsonValue],
    key: str,
    seq: int,
    kind: RefKind | None,
    *,
    required: bool = True,
) -> tuple[ObjRef, ...]:
    if key not in p and not required:
        return ()
    value = p.get(key)
    if not isinstance(value, tuple):
        raise MalformedEventError(f"event {seq}: {key} must be a list of references")
    try:
        return tuple(check_ref(item, kind) for item in value)
    except InvalidRefError as exc:
        raise MalformedEventError(f"event {seq}: {key}: {exc}") from exc


__all__ = [
    "EVENT_KINDS",
    "INPUT_KINDS",
    "OUTPUT_KINDS",
    "EventKind",
    "InputKind",
    "JsonValue",
    "LedgerEvent",
    "MalformedEventError",
    "OutputKind",
    "ReadPrimitive",
    "TaskInput",
    "TaskOutput",
    "WriteOp",
    "freeze_json",
    "parse_event",
    "task_input",
    "task_output",
]
