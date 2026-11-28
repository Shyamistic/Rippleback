"""Independent well-formedness check of a generated log (X12b).

It reads only the event bodies and the version table, never the generator's state, and checks the
three things the work item names: events.schema.json, D00-56 (no forward references) and the store
semantics of tools.md (live-version reads, base versions, tombstones, FIFO claims, message flow).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

_SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts" / "events.schema.json").read_text("utf-8")
)
_VALIDATOR = Draft202012Validator(
    {"$schema": _SCHEMA["$schema"], "$defs": _SCHEMA["$defs"], "$ref": "#/$defs/event_body"}
)


_SHAPES: dict[str, list[str]] = {}
_DIGITS = re.compile(r"\d+")


def check(
    events: list[dict[str, Any]], vtab: list[dict[str, Any]], schema: str = "shape"
) -> list[str]:
    """``schema`` is "shape" (validate each distinct event shape once, ids and numbers masked, since
    ids follow one pattern), "all" (validate every event) or "off"."""
    errs: list[str] = []
    for e in events if schema != "off" else ():
        shape = _DIGITS.sub("0", json.dumps(e, sort_keys=True)) if schema == "shape" else None
        if shape is None or shape not in _SHAPES:
            found = [f"schema: {m.message[:80]}" for m in _VALIDATOR.iter_errors(e)]
            if shape is not None:
                _SHAPES[shape] = found
        else:
            found = _SHAPES[shape]
        errs += [f"seq {e['seq']}: {m}" for m in found]
    live: dict[str, str] = {}  # latest version per key, a tombstone once deleted
    dead: set[str] = set()
    seen_versions: set[str] = set()
    key_of: dict[str, str] = {}
    table_of: dict[str, str] = {}
    for v in vtab:
        live[v["record_key"]] = v["version_id"]
        seen_versions.add(v["version_id"])
        key_of[v["version_id"]] = v["record_key"]
        table_of[v["version_id"]] = v["table"]
    sent: dict[str, str] = {}
    delivered: set[str] = set()
    queue: list[str] = []
    seeded_claims = 0
    spawned: set[str] = set()
    children = {e["payload"]["child_task"][5:] for e in events if e["kind"] == "spawn"}
    started: set[str] = set()
    created: set[str] = set(live)
    prev: dict[str, Any] | None = None
    for e in events:
        seq, kind, p, t = e["seq"], e["kind"], e["payload"], e["task_id"]
        if seq != (prev["seq"] + 1 if prev else 1):
            errs.append(f"seq {seq}: not consecutive")
        if t in children and t not in spawned:
            errs.append(f"seq {seq}: task {t} acts before it is spawned")
        if kind == "task_start" and t in started:
            errs.append(f"seq {seq}: task_start is not the first event of {t}")
        started.add(t)
        if kind == "read":
            if p["primitive"] == "key_lookup":
                want = {live[k] for k in p["record_keys"] if k in live}
                if set(p["versions"]) != want:
                    errs.append(f"seq {seq}: read does not return the live versions")
            elif p["primitive"] == "queue_claim":
                c = p["claimed"]
                if c.startswith("queue_item:"):
                    if c != f"queue_item:q{seeded_claims}" or queue_claimed_msg(sent, delivered, queue):
                        errs.append(f"seq {seq}: seeded claim out of FIFO order")
                    seeded_claims += 1
                else:
                    pend = [m for m in queue if m not in delivered]
                    if not pend or pend[0] != c:
                        errs.append(f"seq {seq}: claim is not the oldest message")
                    delivered.add(c)
        elif kind == "msg_deliver":
            m = p["message"]
            if m not in sent:
                errs.append(f"seq {seq}: deliver of a message not sent")
            claimed_now = prev and prev["kind"] == "read" and prev["payload"].get("claimed") == m
            if not claimed_now:
                if sent.get(m) != "a2a" or m in delivered:
                    errs.append(f"seq {seq}: deliver without claim")
                delivered.add(m)
        elif kind == "predicate_read":
            for v in p["result_versions"]:
                if v not in seen_versions:
                    errs.append(f"seq {seq}: forward reference {v}")
                elif live.get(key_of[v]) != v or key_of[v] in dead or table_of[v] != p["table"]:
                    errs.append(f"seq {seq}: {v} is not a live row of {p['table']}")
        elif kind == "write":
            k, op, base = p["record_key"], p["op"], p["base_version"]
            if op == "create":
                if base is not None or k in created:
                    errs.append(f"seq {seq}: create of an existing key or with a base")
                created.add(k)
            elif base != live.get(k) or k in dead or base not in seen_versions:
                errs.append(f"seq {seq}: base is not the live version")
            elif table_of.get(base) != p["table"]:
                errs.append(f"seq {seq}: table differs from the base's")
            if p["version"] in seen_versions:
                errs.append(f"seq {seq}: version written twice")
            seen_versions.add(p["version"])
            key_of[p["version"]], table_of[p["version"]] = k, p["table"]
            live[k] = p["version"]
            if op == "delete":
                dead.add(k)
        elif kind == "tool_result":
            for r in p["derived_from"]:
                if r.startswith("version:") and r not in seen_versions:
                    errs.append(f"seq {seq}: forward reference {r}")
        elif kind == "msg_send":
            sent[p["message"]] = p["protocol"]
            if p["protocol"] == "mcp_msg":
                queue.append(p["message"])
        elif kind == "spawn":
            c = p["child_task"][5:]
            if c in spawned:
                errs.append(f"seq {seq}: task {c} spawned twice")
            spawned.add(c)
            if p["from_message"] is not None and p["from_message"] not in sent:
                errs.append(f"seq {seq}: spawn names a message not sent")
        prev = e
    return errs


def queue_claimed_msg(sent: dict[str, str], delivered: set[str], queue: list[str]) -> bool:
    """A seeded item is only claimable before any message was claimed."""
    return any(m in delivered for m in queue)
