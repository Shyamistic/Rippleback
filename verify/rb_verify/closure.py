"""A second implementation of the closure specification for check 3."""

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
        rule_order = {"R1": 0, "R2": 1, "R3": 2, "R4": 3}
        return (
            self.via_seq if self.via_seq is not None else -1,
            rule_order.get(self.rule, 99),
            self.via_from or "",
        )


@dataclass(frozen=True)
class ClosureResult:
    members: dict[str, Attribution]
    damage_set_hash: str


InputCause = tuple[str, str, str | None]

_INPUT_KINDS = {"task_start", "read", "predicate_read", "msg_deliver", "tool_result"}
_OUTPUT_KINDS = {"write", "msg_send", "effect_submit", "spawn"}


def closure(roots: list[str], events: list[JsonObject]) -> ClosureResult:
    """Compute the monotone fixed point defined by closure_spec.md."""
    members: dict[str, Attribution] = {root: Attribution("R1", None, None) for root in roots}
    fault_only: set[str] = set()
    task_roots = {root for root in roots if root.startswith("task:")}
    ordered_events = sorted(events, key=lambda event: _integer(event.get("seq")) or 0)
    version_info = _version_info(ordered_events)

    changed = True
    while changed:
        changed = False
        for event in ordered_events:
            kind = event.get("kind")
            task = _task_ref(event)
            if not isinstance(kind, str) or task is None:
                continue
            if kind in _INPUT_KINDS:
                causes = _input_causes(event, members, version_info)
                if causes:
                    candidate = _best_input_candidate(causes)
                    changed |= _add_member(
                        members,
                        task,
                        Attribution(
                            candidate[1],
                            candidate[0],
                            _integer(event.get("seq")),
                            candidate[2],
                        ),
                    )
            if kind in _OUTPUT_KINDS:
                cause = _output_cause(
                    task,
                    event,
                    ordered_events,
                    members,
                    version_info,
                    fault_only,
                    task_roots,
                )
                if cause is None:
                    continue
                produced = _product_ref(event)
                if produced is None:
                    continue
                changed |= _add_member(
                    members,
                    produced,
                    Attribution("R3", task, _integer(event.get("seq"))),
                )
                if kind == "spawn" and produced not in task_roots:
                    if produced not in fault_only:
                        fault_only.add(produced)
                        changed = True
                    existing = members.get(produced)
                    if existing is not None and not existing.fault_only:
                        members[produced] = Attribution(
                            existing.rule,
                            existing.via_from,
                            existing.via_seq,
                            existing.refinement,
                            True,
                        )
                        changed = True
    return ClosureResult(members, sha256_jcs(sorted(members)).lower())


def _version_info(events: list[JsonObject]) -> dict[str, tuple[str, int]]:
    result: dict[str, tuple[str, int]] = {}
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
            table = payload.get("table")
            if isinstance(table, str):
                result[payload["version"]] = (table, seq)
    return result


def _input_causes(
    event: JsonObject,
    members: dict[str, Attribution],
    version_info: dict[str, tuple[str, int]],
) -> list[InputCause]:
    kind = event.get("kind")
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return []
    if kind == "task_start":
        config = payload.get("config_version")
        ref = f"config:{config}" if isinstance(config, str) else None
        return [(ref, "R2", None)] if ref is not None and ref in members else []
    if kind == "read":
        primitive_value = payload.get("primitive")
        primitive = primitive_value if isinstance(primitive_value, str) else None
        if primitive == "queue_claim":
            claimed = payload.get("claimed")
            return (
                [(claimed, "R2", "P2")] if isinstance(claimed, str) and claimed in members else []
            )
        candidates: list[str] = []
        if primitive is None:
            return []
        keys = {
            "key_lookup": ("versions",),
            "memory_get": ("versions",),
            "doc_get": ("versions", "documents"),
        }.get(primitive, ())
        for key in keys:
            values = payload.get(key)
            if isinstance(values, list):
                candidates.extend(
                    value for value in values if isinstance(value, str) and value in members
                )
        return [(ref, "R2", None) for ref in candidates]
    if kind == "msg_deliver":
        message = payload.get("message")
        return [(message, "R2", None)] if isinstance(message, str) and message in members else []
    if kind == "tool_result":
        values = payload.get("derived_from")
        if not isinstance(values, list):
            return []
        return [
            (value, "R2", None) for value in values if isinstance(value, str) and value in members
        ]
    if kind == "predicate_read":
        result = payload.get("result_versions")
        direct = (
            [value for value in result if isinstance(value, str) and value in members]
            if isinstance(result, list)
            else []
        )
        causes: list[InputCause] = [(value, "R4", None) for value in direct]
        table = payload.get("table")
        predicate = payload.get("predicate")
        mutable = payload.get("mutable_fields")
        if (
            not isinstance(table, str)
            or not isinstance(predicate, dict)
            or not isinstance(mutable, list)
        ):
            return causes
        fields = predicate.get("fields")
        if not isinstance(fields, list) or not set(fields).intersection(mutable):
            return causes
        seq = _integer(event.get("seq"))
        if seq is None:
            return causes
        phantom: list[str] = []
        for ref in members:
            if not ref.startswith("version:"):
                continue
            info = version_info.get(ref)
            if info is not None and info[0] == table and info[1] < seq:
                phantom.append(ref)
        causes.extend((ref, "R4", None) for ref in phantom)
        return causes
    return []


def _best_input_candidate(causes: list[InputCause]) -> InputCause:
    rule_order = {"R2": 1, "R4": 3}
    return min(causes, key=lambda item: (rule_order.get(item[1], 99), item[0], item[2] or ""))


def _output_cause(
    task: str,
    event: JsonObject,
    events: list[JsonObject],
    members: dict[str, Attribution],
    version_info: dict[str, tuple[str, int]],
    fault_only: set[str],
    task_roots: set[str],
) -> InputCause | None:
    if task in fault_only or task in task_roots:
        return (task, "R3", None)
    output_seq = _integer(event.get("seq"))
    if output_seq is None:
        return None
    candidates: list[tuple[int, InputCause]] = []
    for candidate_event in events:
        if _task_ref(candidate_event) != task or candidate_event.get("kind") not in _INPUT_KINDS:
            continue
        candidate_seq = _integer(candidate_event.get("seq"))
        if candidate_seq is None or candidate_seq >= output_seq:
            continue
        for cause in _input_causes(candidate_event, members, version_info):
            candidates.append((candidate_seq, cause))
    if not candidates:
        return None
    _, cause = min(
        candidates,
        key=lambda item: (
            item[0],
            {"R2": 1, "R4": 3}.get(item[1][1], 99),
            item[1][0],
        ),
    )
    return cause


def _add_member(members: dict[str, Attribution], ref: str, candidate: Attribution) -> bool:
    current = members.get(ref)
    if current is None or candidate.rank() < current.rank():
        members[ref] = candidate
        return True
    if candidate.fault_only and not current.fault_only:
        members[ref] = Attribution(
            current.rule,
            current.via_from,
            current.via_seq,
            current.refinement,
            True,
        )
        return True
    return False


def _task_ref(event: JsonObject) -> str | None:
    task_id = event.get("task_id")
    if isinstance(task_id, str):
        return f"task:{task_id}"
    payload = event.get("payload")
    if isinstance(payload, dict) and isinstance(payload.get("task"), str):
        value = payload["task"]
        return value if value.startswith("task:") else f"task:{value}"
    return None


def _product_ref(event: JsonObject) -> str | None:
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return None
    kind = event.get("kind")
    if not isinstance(kind, str):
        return None
    field = {
        "write": "version",
        "msg_send": "message",
        "effect_submit": "effect",
        "spawn": "child_task",
    }.get(kind)
    value = payload.get(field) if field is not None else None
    return value if isinstance(value, str) else None


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
