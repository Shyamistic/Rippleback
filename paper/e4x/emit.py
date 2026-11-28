"""Turn a generated log (ops) into event bodies, a version table and its object list (X12b)."""

from __future__ import annotations

from typing import Any

import worlds

H0 = "0" * 64
H1 = "1" * 64


def field_names(ops: tuple[tuple[Any, ...], ...], tabs: dict[int, Any]) -> dict[tuple[int, int], str]:
    """Field name by (table, fid): class letter plus first-use index within that class."""
    names: dict[tuple[int, int], str] = {}
    count = {"m": 0, "i": 0}
    cls = {tab: dict(f) for tab, f in tabs.items()}
    for op in ops:
        if op[0] == "pred":
            for f in op[3]:
                if (op[2], f) not in names:
                    c = cls[op[2]][f]
                    names[(op[2], f)] = f"{c}{count[c]}"
                    count[c] += 1
    return names


def objects(ops: tuple[tuple[Any, ...], ...], seeds: tuple[tuple[str, int], ...]) -> list[str]:
    """Every object the log names, in order of first appearance."""
    seen: dict[str, None] = {}

    def add(ref: str) -> None:
        seen.setdefault(ref, None)

    for vid, _ in seeds:
        add(f"version:{vid}")
    for op in ops:
        k = op[0]
        add(f"task:T{op[1]}")
        if k == "start":
            add(f"config:C{op[2]}")
        elif k == "doc":
            add(f"document:D{op[2]}")
        elif k == "claim":
            add(op[2])
        elif k == "deliver":
            add(f"message:m{op[2]}")
        elif k in ("tool", "toolerr"):
            for r in op[2] if k == "tool" else op[3]:
                add(r if ":" in r else f"version:{r}")
        elif k == "write":
            add(f"version:{op[4]}")
        elif k == "send":
            add(f"message:m{op[2]}")
        elif k == "effect":
            add(f"effect:e{op[2]}")
        elif k == "spawn":
            add(f"task:T{op[2]}")
    return list(seen)


def events(
    ops: tuple[tuple[Any, ...], ...],
    keys: dict[int, Any],
    tabs: dict[int, Any],
    seeds: tuple[tuple[str, int], ...],
    table_patch: dict[int, int | None] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Event bodies and the version table (seeded versions) of a generated log."""
    fnames = field_names(ops, tabs)
    cls = {tab: dict(f) for tab, f in tabs.items()}
    mutable_names: dict[int, list[str]] = {}
    for (tab, fid), name in fnames.items():
        if cls[tab][fid] == "m":
            mutable_names.setdefault(tab, []).append(name)
    spawn_msg = {op[2]: op[3] for op in ops if op[0] == "spawn"}
    tab_of = {k: v[0] for k, v in keys.items()}
    if table_patch:
        tab_of.update(table_patch)
    out: list[dict[str, Any]] = []
    for op in ops:
        seq = len(out) + 1
        t = op[1]
        kind, p = _event(op, seq, tab_of, fnames, mutable_names, spawn_msg)
        out.append(
            {
                "seq": seq,
                "ts": f"2026-01-01T{seq // 3600:02d}:{seq // 60 % 60:02d}:{seq % 60:02d}Z",
                "agent_id": f"A{t}",
                "task_id": f"T{t}",
                "kind": kind,
                "epoch": 0,
                "payload": p,
            }
        )
    vtab = [
        {
            "version_id": f"version:{vid}",
            "record_key": f"K{kid}",
            "table": f"B{tab_of[kid]}" if tab_of[kid] is not None else "Bz",
            "op": "create",
            "writer_event_seq": None,
        }
        for vid, kid in seeds
    ]
    return out, vtab


def _event(
    op: tuple[Any, ...],
    seq: int,
    tab_of: dict[int, int | None],
    fnames: dict[tuple[int, int], str],
    mutable_names: dict[int, list[str]],
    spawn_msg: dict[int, int | None],
) -> tuple[str, dict[str, Any]]:
    k, t = op[0], op[1]
    if k == "start":
        child_msg = spawn_msg.get(t)
        return "task_start", {
            "task": f"task:T{t}",
            "role": "worker",
            "config_version": f"C{op[2]}",
            "context_id": f"X{t}",
            "parent_message": None if child_msg is None else f"message:m{child_msg}",
            "redo_of": None,
        }
    if k == "get":
        return "read", {
            "primitive": "key_lookup",
            "versions": [f"version:{v}" for v in op[3]],
            "record_keys": [f"K{x}" for x in op[2]],
        }
    if k == "doc":
        return "read", {"primitive": "doc_get", "versions": [], "documents": [f"document:D{op[2]}"]}
    if k == "claim":
        return "read", {
            "primitive": "queue_claim",
            "versions": [],
            "queue": "q",
            "claimed": op[2],
        }
    if k == "deliver":
        return "msg_deliver", {
            "message": f"message:m{op[2]}",
            "to_task": f"task:T{t}",
            "to_agent": f"A{t}",
        }
    if k == "pred":
        tab = op[2]
        names = sorted(fnames[(tab, f)] for f in op[3])
        return "predicate_read", {
            "predicate_id": f"p{seq}",
            "table": f"B{tab}",
            "predicate": {"expr": " and ".join(f"{n} = ?" for n in names), "fields": names},
            "mutable_fields": sorted(mutable_names.get(tab, [])),
            "result_versions": [f"version:{v}" for v in sorted(op[4], key=lambda x: int(x[1:]))],
        }
    if k in ("tool", "toolerr"):
        derived = op[2] if k == "tool" else op[3]
        body: dict[str, Any] = {
            "call_id": f"c{seq}",
            "tool": "ext.lookup" if k == "tool" else "store.get",
            "status": "ok" if k == "tool" else "error",
            "result_hash": H0,
            "derived_from": [r if ":" in r else f"version:{r}" for r in derived],
        }
        if k == "toolerr":
            body["error_code"] = op[2]
        return "tool_result", body
    if k == "write":
        _, _, kind, kid, vid, base = op
        tab = tab_of[kid]
        return "write", {
            "version": f"version:{vid}",
            "record_key": f"K{kid}",
            "table": f"B{tab}",
            "op": kind,
            "base_version": None if base is None else f"version:{base}",
            "value_hash": H1,
        }
    if k == "send":
        return "msg_send", {
            "message": f"message:m{op[2]}",
            "to_agent": "Aq",
            "payload_hash": H0,
            "protocol": op[3],
        }
    if k == "effect":
        return "effect_submit", {
            "effect": f"effect:e{op[2]}",
            "kind": "bank.payout",
            "class": "irreversible",
            "idempotency_key": f"k{op[2]}",
            "args_hash": H0,
            "hold_until": None,
        }
    fm = op[3]
    return "spawn", {
        "child_task": f"task:T{op[2]}",
        "from_message": None if fm is None else f"message:m{fm}",
        "role": "worker",
    }


__all__ = ["events", "objects", "field_names", "worlds"]
