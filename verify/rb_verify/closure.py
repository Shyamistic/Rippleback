"""A second implementation of the revision-2.2 closure specification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .canonical import sha256_jcs
from .models import JsonObject


@dataclass(frozen=True)
class Attribution:
    rule: str
    via_from: str | None
    via_seq: int | None
    refinement: str | None = None
    fault_only: bool = False

    def rank(self) -> tuple[int, int, str]:
        return (
            self.via_seq if self.via_seq is not None else -1,
            {"R1": 0, "R2": 1, "R3": 2, "R4": 3}.get(self.rule, 99),
            self.via_from or "",
        )


@dataclass(frozen=True)
class ClosureResult:
    members: dict[str, Attribution]
    damage_set_hash: str


@dataclass(frozen=True)
class VersionInfo:
    table: str
    op: str
    seq: int | None
    record_key: str | None = None


@dataclass(frozen=True)
class _Tombstones:
    """Rule R4(b), revision 2.2: the epoch-0 `delete` writes of the view as (seq, version, record
    key), the roots, and the seqs of the tainted write events (shared with the closure loop)."""

    deletes: list[tuple[int, str, str]]
    roots: frozenset[str]
    tainted_outputs: set[int]


_INPUT_KINDS = {"task_start", "read", "predicate_read", "msg_deliver", "tool_result"}
_OUTPUT_KINDS = {"write", "msg_send", "effect_submit", "spawn"}


def closure(
    roots: list[str],
    events: list[JsonObject],
    versions: list[JsonObject] | None = None,
) -> ClosureResult:
    """Compute the monotone fixed point defined by closure_spec.md revision 2.2."""
    members = {root: Attribution("R1", None, None) for root in roots}
    task_roots = {root for root in roots if root.startswith("task:")}
    ordered = sorted(events, key=lambda e: _integer(e.get("seq")) or 0)
    info = _version_info(ordered, versions or [])
    tainted_inputs: set[int] = set()
    tainted_outputs: set[int] = set()
    fault_only: set[str] = set()
    tombs = _Tombstones(_epoch0_deletes(ordered), frozenset(roots), tainted_outputs)
    changed = True
    while changed:
        changed = False
        for event in ordered:
            seq = _integer(event.get("seq"))
            kind = event.get("kind")
            task = _task_ref(event)
            if seq is None or not isinstance(kind, str) or task is None:
                continue
            if kind in _INPUT_KINDS and seq not in tainted_inputs:
                causes = _input_causes(event, members, info, ordered, tombs)
                if task in task_roots and kind == "task_start":
                    causes = [(task, "R2", None)]
                if causes:
                    tainted_inputs.add(seq)
                    candidate = min(causes, key=_cause_rank)
                    changed |= _add_member(
                        members,
                        task,
                        Attribution(candidate[1], candidate[0], seq, candidate[2]),
                    )
            if kind in _OUTPUT_KINDS and seq not in tainted_outputs:
                cause = _output_cause(
                    event, ordered, members, info, tainted_inputs, fault_only, task_roots, tombs
                )
                if cause is not None:
                    tainted_outputs.add(seq)
                    product = _product_ref(event)
                    if product is not None:
                        changed |= _add_member(members, product, Attribution("R3", task, seq))
                    if kind == "spawn" and product is not None:
                        if product not in fault_only:
                            fault_only.add(product)
                            changed = True
                        changed |= _set_fault_only(members, product)
            if kind == "write":
                payload = event.get("payload")
                if not isinstance(payload, dict):
                    continue
                product = payload.get("version")
                if not isinstance(product, str):
                    continue
                epoch = _integer(event.get("epoch")) or 0
                source = payload.get("restored_from") if epoch >= 1 else payload.get("base_version")
                if (
                    isinstance(source, str)
                    and source in members
                    and (epoch == 0 or payload.get("restored_from") is not None)
                ):
                    changed |= _add_member(
                        members,
                        product,
                        Attribution("R3", source, seq),
                    )
    for ref in fault_only:
        _set_fault_only(members, ref)
    return ClosureResult(members, sha256_jcs(sorted(members)).lower())


def _version_info(events: list[JsonObject], versions: list[JsonObject]) -> dict[str, VersionInfo]:
    result: dict[str, VersionInfo] = {}
    for line in versions:
        version_id = line.get("version_id")
        table, op = line.get("table"), line.get("op")
        if isinstance(version_id, str) and isinstance(table, str) and isinstance(op, str):
            writer = line.get("writer_event_seq")
            key = line.get("record_key")
            result[version_id] = VersionInfo(
                table,
                op,
                writer if isinstance(writer, int) else None,
                key if isinstance(key, str) else None,
            )
    for event in events:
        if event.get("kind") != "write":
            continue
        payload = event.get("payload")
        seq = _integer(event.get("seq"))
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("version"), str)
            and seq is not None
        ):
            table, op = payload.get("table"), payload.get("op")
            key = payload.get("record_key")
            if isinstance(table, str) and isinstance(op, str):
                result[payload["version"]] = VersionInfo(
                    table, op, seq, key if isinstance(key, str) else None
                )
    return result


def _epoch0_deletes(events: list[JsonObject]) -> list[tuple[int, str, str]]:
    found: list[tuple[int, str, str]] = []
    for event in events:
        payload = event.get("payload")
        seq = _integer(event.get("seq"))
        if event.get("kind") != "write" or not isinstance(payload, dict) or seq is None:
            continue
        version, key = payload.get("version"), payload.get("record_key")
        if (
            payload.get("op") == "delete"
            and (_integer(event.get("epoch")) or 0) == 0
            and isinstance(version, str)
            and isinstance(key, str)
        ):
            found.append((seq, version, key))
    return found


def _superseded(ref: str, meta: VersionInfo, read_seq: int, tombs: _Tombstones) -> bool:
    """Closure_spec.md R4(b), revision 2.2: a clean epoch-0 tombstone of the version's record key
    at or after the version and before the read. A version written before the view counts as
    position 0."""
    if meta.record_key is None:
        return False
    start = meta.seq if meta.seq is not None else 0
    return any(
        key == meta.record_key
        and start <= seq < read_seq
        and seq not in tombs.tainted_outputs
        and version not in tombs.roots
        for seq, version, key in tombs.deletes
    )


def _input_causes(
    event: JsonObject,
    members: dict[str, Attribution],
    info: dict[str, VersionInfo],
    events: list[JsonObject],
    tombs: _Tombstones,
) -> list[tuple[str, str, str | None]]:
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return []
    kind = event.get("kind")
    if kind == "task_start":
        config = payload.get("config_version")
        ref = f"config:{config}" if isinstance(config, str) else ""
        return [(ref, "R2", None)] if ref in members else []
    if kind == "read":
        primitive = payload.get("primitive")
        if not isinstance(primitive, str):
            return []
        if primitive == "queue_claim":
            claimed_ref = payload.get("claimed")
            return (
                [(claimed_ref, "R2", "P2")]
                if isinstance(claimed_ref, str) and claimed_ref in members
                else []
            )
        primitive_fields: dict[str, tuple[str, ...]] = {
            "key_lookup": ("versions",),
            "memory_get": ("versions",),
            "doc_get": ("versions", "documents"),
        }
        refs = [
            v
            for name in primitive_fields.get(primitive, ())
            for v in payload.get(name, [])
            if isinstance(v, str)
        ]
        return [(ref, "R2", None) for ref in refs if ref in members]
    if kind == "msg_deliver":
        msg_ref = payload.get("message")
        return [(msg_ref, "R2", None)] if isinstance(msg_ref, str) and msg_ref in members else []
    if kind == "tool_result":
        return [
            (ref, "R2", None)
            for ref in payload.get("derived_from", [])
            if isinstance(ref, str) and ref in members
        ]
    if kind != "predicate_read":
        return []
    causes: list[tuple[str, str, str | None]] = [
        (ref, "R4", None)
        for ref in payload.get("result_versions", [])
        if isinstance(ref, str) and ref in members
    ]
    table, predicate, mutable = (
        payload.get("table"),
        payload.get("predicate"),
        payload.get("mutable_fields"),
    )
    seq = _integer(event.get("seq"))
    if (
        not isinstance(table, str)
        or not isinstance(predicate, dict)
        or not isinstance(mutable, list)
        or seq is None
    ):
        return causes
    fields = predicate.get("fields")
    if not isinstance(fields, list):
        return causes
    for ref in members:
        if not ref.startswith("version:"):
            continue
        meta = info.get(ref)
        if meta is None or meta.table != table or (meta.seq is not None and meta.seq >= seq):
            continue
        relevant = meta.op in {"create", "delete"} or bool(set(fields).intersection(mutable))
        if relevant and not _superseded(ref, meta, seq, tombs):
            causes.append((ref, "R4", None))
    return causes


def _output_cause(
    event: JsonObject,
    events: list[JsonObject],
    members: dict[str, Attribution],
    info: dict[str, VersionInfo],
    tainted_inputs: set[int],
    fault_only: set[str],
    task_roots: set[str],
    tombs: _Tombstones,
) -> tuple[str, str, str | None] | None:
    task = _task_ref(event)
    seq = _integer(event.get("seq"))
    if task is None or seq is None:
        return None
    if task in fault_only or task in task_roots:
        return (task, "R3", None)
    candidates: list[tuple[int, tuple[str, str, str | None]]] = []
    for prior in events:
        if _task_ref(prior) != task or _integer(prior.get("seq")) not in tainted_inputs:
            continue
        prior_seq = _integer(prior.get("seq"))
        if prior_seq is not None and prior_seq < seq:
            causes = _input_causes(prior, members, info, events, tombs)
            if causes:
                candidates.extend((prior_seq, cause) for cause in causes)
    if not candidates:
        return None
    return min(candidates, key=lambda x: (x[0], _cause_rank(x[1])))[1]


def _cause_rank(cause: tuple[str, str, str | None]) -> tuple[int, str, str]:
    return ({"R2": 1, "R4": 3}.get(cause[1], 99), cause[0], cause[2] or "")


def _add_member(members: dict[str, Attribution], ref: str, candidate: Attribution) -> bool:
    current = members.get(ref)
    if current is None or candidate.rank() < current.rank():
        members[ref] = candidate
        return True
    return False


def _set_fault_only(members: dict[str, Attribution], ref: str) -> bool:
    current = members.get(ref)
    if current is None or current.fault_only:
        return False
    members[ref] = Attribution(
        current.rule, current.via_from, current.via_seq, current.refinement, True
    )
    return True


def _task_ref(event: JsonObject) -> str | None:
    value = event.get("task_id")
    if isinstance(value, str):
        return f"task:{value}"
    payload = event.get("payload")
    value = payload.get("task") if isinstance(payload, dict) else None
    if isinstance(value, str):
        return value if value.startswith("task:") else f"task:{value}"
    return None


def _product_ref(event: JsonObject) -> str | None:
    payload = event.get("payload")
    fields: dict[str, str] = {
        "write": "version",
        "msg_send": "message",
        "effect_submit": "effect",
        "spawn": "child_task",
    }
    kind = event.get("kind")
    field = fields.get(kind) if isinstance(kind, str) else None
    value = payload.get(field) if isinstance(payload, dict) and field else None
    return value if isinstance(value, str) else None


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
