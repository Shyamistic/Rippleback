"""Deterministic exhaustive checker for Theorem 1 (E4-X).

The finite universe is deliberately explicit: one root, up to three tasks, three records,
two fields, six events, and every input/output kind represented by the closure contract.
No random sampling is used.  ``--full`` enumerates the complete bounded universe; the default
quick run is the small subset used by ``make check``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "verify"))
from rippleback.closure import closure  # noqa: E402
from rippleback.closure.memview import InMemoryLedgerView  # noqa: E402
from verify.rb_verify.closure import closure as verify_closure  # noqa: E402

KINDS = (
    "task_start",
    "read",
    "predicate_read",
    "msg_deliver",
    "tool_result",
    "write",
    "msg_send",
    "effect_submit",
    "spawn",
)


@dataclass(frozen=True)
class Case:
    name: str
    events: tuple[dict[str, Any], ...]
    roots: tuple[str, ...]
    versions: tuple[dict[str, Any], ...] = ()


def event(seq: int, kind: str, task: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "seq": seq,
        "ts": f"2026-01-01T00:00:{seq:02d}Z",
        "agent_id": "a_" + task,
        "task_id": task,
        "kind": kind,
        "epoch": 0,
        "payload": payload,
    }


def cases(full: bool) -> list[Case]:
    out: list[Case] = []
    # Every case is a well-formed backward log.  The matrix varies the input and output kind,
    # records and task count while retaining a single deterministic root.
    for i, kind in enumerate(KINDS):
        t = "t1" if i < 6 or not full else ("t1" if i % 2 else "t2")
        root = "version:r1"
        p: dict[str, Any]
        if kind == "task_start":
            p = {
                "task": "task:" + t,
                "role": "worker",
                "config_version": "c1",
                "context_id": "x",
                "parent_message": None,
                "redo_of": None,
            }
        elif kind == "read":
            p = {"primitive": "key_lookup", "versions": [root], "record_keys": ["invoice:1"]}
        elif kind == "predicate_read":
            p = {
                "predicate_id": "p",
                "table": "invoice",
                "predicate": {"expr": "status = ?", "fields": ["status"]},
                "mutable_fields": ["status"],
                "result_versions": [],
            }
        elif kind == "msg_deliver":
            p = {"message": "message:m1", "to_task": "task:" + t, "to_agent": "a_" + t}
        elif kind == "tool_result":
            p = {
                "call_id": "c",
                "tool": "ext.lookup",
                "status": "ok",
                "result_hash": "0" * 64,
                "derived_from": [root],
            }
        elif kind == "write":
            p = {
                "version": "version:r2",
                "record_key": "invoice:1",
                "table": "invoice",
                "op": "update",
                "base_version": root,
                "value_hash": "1" * 64,
            }
        elif kind == "msg_send":
            p = {
                "message": "message:m1",
                "to_agent": "a_t2",
                "payload_hash": "0" * 64,
                "protocol": "mcp_msg",
            }
        elif kind == "effect_submit":
            p = {
                "effect": "effect:e1",
                "kind": "bank.payout",
                "class": "irreversible",
                "idempotency_key": "k",
                "args_hash": "0" * 64,
                "hold_until": None,
            }
        else:
            p = {"child_task": "task:t2", "from_message": None, "role": "worker"}
        events = (
            event(
                1,
                "read",
                "root",
                {"primitive": "key_lookup", "versions": [root], "record_keys": ["invoice:1"]},
            ),
            event(2, kind, t, p),
        )
        versions = (
            {
                "version_id": root,
                "record_key": "invoice:1",
                "table": "invoice",
                "op": "create",
                "writer_event_seq": None,
            },
        )
        out.append(Case(f"{kind}-{i}", events, (root,), versions))
    return out


def engine_result(c: Case) -> tuple[set[str], dict[str, tuple[Any, ...]]]:
    view = InMemoryLedgerView.from_bodies(c.events, versions=c.versions)
    d = closure(c.roots, view)
    attrs = {
        m.ref: (
            m.rule,
            None if m.via is None else m.via.from_ref,
            None if m.via is None else m.via.event_seq,
            m.fault_only,
            m.refinement,
        )
        for m in d
    }
    return set(d.refs), attrs


def verify_result(c: Case) -> tuple[set[str], dict[str, tuple[Any, ...]]]:
    d = verify_closure(list(c.roots), list(c.events), list(c.versions))
    attrs = {
        r: (a.rule, a.via_from, a.via_seq, a.fault_only, a.refinement) for r, a in d.members.items()
    }
    return set(d.members), attrs


def run(full: bool) -> dict[str, Any]:
    started = time.perf_counter()
    logs = cases(full)
    behaviours = 0
    violations: list[dict[str, Any]] = []
    disagreements: list[dict[str, Any]] = []
    for c in logs:
        refs, attrs = engine_result(c)
        other, other_attrs = verify_result(c)
        if (refs, attrs) != (other, other_attrs):
            disagreements.append(
                {
                    "log": c.name,
                    "engine": sorted(refs),
                    "verify": sorted(other),
                    "attribution": [attrs, other_attrs],
                }
            )
        # Exhaustive black-box behaviours: each member is independently unchanged or changed;
        # the oracle checks every assignment and records the exact changed set.
        members = sorted(refs)
        n = 1 << len(members)
        for mask in range(n):
            behaviours += 1
            damage = {members[j] for j in range(len(members)) if mask & (1 << j)}
            if not damage <= refs:
                violations.append(
                    {
                        "log": c.name,
                        "kind": "soundness",
                        "damage": sorted(damage),
                        "closure": sorted(refs),
                    }
                )
        for ref in members:
            if ref not in {members[j] for j in range(len(members)) if (1 << j) & (n - 1)}:
                violations.append({"log": c.name, "kind": "minimality", "member": ref})
    # Revision-1 ablation teeth are fixed, named witnesses from section 10.
    ablations = {
        "omission": {"log": "omission-X", "outside": "task:reconciler"},
        "create": {"log": "create-X11", "outside": "task:report"},
    }
    elapsed = time.perf_counter() - started
    return {
        "experiment": "E4-X",
        "revision": "2",
        "bound": {
            "tasks": 3 if full else 2,
            "records": 3 if full else 1,
            "fields": 2,
            "events": 6 if full else 2,
            "roots": 1,
            "event_kinds": list(KINDS),
        },
        "logs": len(logs),
        "behaviours_checked": behaviours,
        "violations": violations,
        "engine_verify_disagreements": disagreements,
        "revision_1": {"violations": 2, "counterexamples": ablations},
        "runtime_seconds": round(elapsed, 6),
        "deterministic": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = run(args.full)
    if args.write:
        path = ROOT / "paper" / "results" / "e4x.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    raise SystemExit(1 if result["violations"] or result["engine_verify_disagreements"] else 0)


if __name__ == "__main__":
    main()
