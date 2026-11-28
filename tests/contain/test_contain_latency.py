"""W07 acceptance: fence install under 1 s, measured on a 15,000-event log in the gateway core."""

from __future__ import annotations

import random
import time
from typing import Any

import anyio
from contain_support import rig

from rippleback.gateway.events import PendingEvent

EVENTS = 15_000
KEYS = 300


def synthetic_log(seed: int) -> tuple[list[dict[str, Any]], str]:
    """Tasks that read a live record, sometimes query by a mutable field (so R4(b) spreads the
    damage widely), and write the record they read."""
    rng = random.Random(seed)
    live = {f"invoice:K{k}": f"version:s{k}" for k in range(KEYS)}
    bodies: list[dict[str, Any]] = []
    root = ""
    task = 0
    ts = "2026-11-29T09:00:00Z"

    def add(kind: str, task_id: str | None, payload: dict[str, Any]) -> None:
        agent = None if task_id is None else f"agent-{int(task_id[1:]) % 8}"
        bodies.append(
            {"ts": ts, "agent_id": agent, "task_id": task_id, "kind": kind, "payload": payload}
        )

    for k in range(KEYS):  # seed every record in the log, so every version has a writer
        value = {"version": live[f"invoice:K{k}"], "record_key": f"invoice:K{k}"}
        add(
            "write",
            "t0",
            {
                **value,
                "table": "invoice",
                "op": "create",
                "base_version": None,
                "value_hash": "0" * 64,
            },
        )
    while len(bodies) < EVENTS:
        task += 1
        tid = f"t{task}"
        key = f"invoice:K{rng.randrange(KEYS)}"
        add(
            "task_start",
            tid,
            {
                "task": f"task:{tid}",
                "role": "worker",
                "config_version": "c1",
                "context_id": f"x{task}",
                "parent_message": None,
                "redo_of": None,
            },
        )
        add("read", tid, {"primitive": "key_lookup", "versions": [live[key]], "record_keys": [key]})
        if rng.random() < 0.2:
            add(
                "predicate_read",
                tid,
                {
                    "predicate_id": f"p{task}",
                    "table": "invoice",
                    "predicate": {"expr": "status=approved", "fields": ["status"]},
                    "mutable_fields": ["status"],
                    "result_versions": [live[key]],
                },
            )
        version = f"version:w{task}"
        add(
            "write",
            tid,
            {
                "version": version,
                "record_key": key,
                "table": "invoice",
                "op": "update",
                "base_version": live[key],
                "value_hash": "0" * 64,
            },
        )
        live[key] = version
        add("task_end", tid, {"task": f"task:{tid}", "status": "ok"})
        if task == 50:
            root = version
    return bodies[:EVENTS], root


def test_fence_install_takes_under_one_second_on_a_15000_event_log() -> None:
    bodies, root = synthetic_log(7)

    async def run() -> float:
        async with rig() as r:
            for start in range(0, len(bodies), 100):  # through the gateway's own append path
                batch = [
                    PendingEvent(b["kind"], b["payload"], b["agent_id"], b["task_id"])
                    for b in bodies[start : start + 100]
                ]
                async with r.core.commit_lock:
                    await r.core.append_locked(batch)
            started = time.perf_counter()
            fence = await r.core.containment.install_fence("inc_big", [root])
            elapsed = time.perf_counter() - started
            assert fence.cutoff_seq == EVENTS and len(fence.index.members) > 100
            return elapsed

    elapsed = anyio.run(run)
    assert elapsed < 1.0, f"fence install took {elapsed:.3f} s"
