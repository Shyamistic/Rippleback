"""The ledger as a paged, filtered list of plain one-line actions (ops `get_action_log`).

Payload bodies are never inlined; an item carries the references it read and wrote. Cursors are
`seq:<n>`: the next page starts after event n.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final

from .events import LedgerWriter

MAX_LIMIT: Final = 100
_CHUNK: Final = 500


def _p(event: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, Mapping) else {}


_SUMMARY: Final[dict[str, Callable[[Mapping[str, Any], Mapping[str, Any]], str]]] = {
    "tool_call": lambda e, p: f"{e.get('agent_id')} called {p.get('tool')} ({p.get('decision')})",
    "tool_result": lambda e, p: (
        f"{p.get('tool')} returned {p.get('status')}"
        + (f" {p['error_code']}" if p.get("error_code") else "")
    ),
    "read": lambda e, p: f"{p.get('primitive')} read of {len(_reads(e))} object(s)",
    "predicate_read": lambda e, p: (
        f"query on {p.get('table')} returned {len(p.get('result_versions', []))} version(s)"
    ),
    "write": lambda e, p: f"{p.get('op')} {p.get('record_key')} -> {p.get('version')}",
    "msg_send": lambda e, p: f"sent {p.get('message')} to {p.get('to_agent')}",
    "msg_deliver": lambda e, p: f"{p.get('message')} delivered to {p.get('to_task')}",
    "effect_submit": lambda e, p: f"submitted {p.get('kind')} {p.get('effect')} ({p.get('class')})",
    "effect_release": lambda e, p: f"{p.get('effect')} {p.get('outcome')}",
    "spawn": lambda e, p: f"spawned {p.get('child_task')} as {p.get('role')}",
    "task_start": lambda e, p: (
        f"started {p.get('task')} as {p.get('role')} under config {p.get('config_version')}"
    ),
    "task_end": lambda e, p: f"ended {p.get('task')}: {p.get('status')}",
    "bypass_attempt": lambda e, p: f"{p.get('outcome')}: {p.get('source')} -> {p.get('target')}",
    "config_change": lambda e, p: f"config {p.get('config_version')} for {p.get('agent_id')}",
}


def _reads(event: Mapping[str, Any]) -> list[str]:
    p, kind = _p(event), event.get("kind")
    if kind == "read":
        claimed = [p["claimed"]] if p.get("claimed") else []
        return [*p.get("versions", []), *p.get("documents", []), *claimed]
    if kind == "predicate_read":
        return list(p.get("result_versions", []))
    if kind == "msg_deliver":
        return [str(p.get("message"))]
    return []


def _writes(event: Mapping[str, Any]) -> list[str]:
    key = {"write": "version", "msg_send": "message", "effect_submit": "effect"}.get(
        str(event.get("kind"))
    )
    return [str(_p(event).get(key))] if key else []


def summarize(event: Mapping[str, Any]) -> dict[str, Any]:
    kind, payload = str(event.get("kind")), _p(event)
    describe = _SUMMARY.get(kind)
    return {
        "seq": event.get("seq"),
        "ts": event.get("ts"),
        "agent_id": event.get("agent_id"),
        "task_id": event.get("task_id"),
        "kind": kind,
        "summary": describe(event, payload) if describe else kind,
        "reads": _reads(event),
        "writes": _writes(event),
        "protocol_version": payload.get("protocol_version"),
        "call_id": payload.get("call_id"),
    }


def parse_time(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{value!r} is not an RFC 3339 time") from exc
    if moment.tzinfo is None:
        raise ValueError(f"{value!r} has no time zone")
    return moment


def parse_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    if not cursor.startswith("seq:") or not cursor[4:].isdigit():
        raise ValueError("cursor is not valid")
    return int(cursor[4:])


def query(
    ledger: LedgerWriter,
    *,
    agent_id: str | None = None,
    task_id: str | None = None,
    kinds: frozenset[str] = frozenset(),
    since_seq: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    cursor: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    limit = max(1, min(limit, MAX_LIMIT))
    head = ledger.head
    last = head.seq if head else 0
    seq = max(since_seq or 1, parse_cursor(cursor) + 1)
    items: list[dict[str, Any]] = []
    next_cursor: str | None = None
    while seq <= last and next_cursor is None:
        for event in ledger.events(seq, min(last, seq + _CHUNK - 1)):
            moment = parse_time(str(event["ts"]))
            if until is not None and moment > until:
                return {"items": items, "next_cursor": None, "returned": len(items)}
            if (
                (agent_id is None or event.get("agent_id") == agent_id)
                and (task_id is None or event.get("task_id") == task_id)
                and (not kinds or event.get("kind") in kinds)
                and (since is None or moment >= since)
            ):
                items.append(summarize(event))
                if len(items) == limit:
                    position = int(str(event["seq"]))
                    next_cursor = f"seq:{position}" if position < last else None
                    break
        seq += _CHUNK
    return {"items": items, "next_cursor": next_cursor, "returned": len(items)}
