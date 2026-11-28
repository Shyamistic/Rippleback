"""W07 acceptance: 1,000 randomised trials that inject reads and effects during fence install.

Each trial seeds a tainted task (a tampered record, a created record, tainted messages), lets four
workers run random calls concurrently with the fence install, and lets every upstream answer wait
a random number of event-loop turns, so installs land between a read's answer and its commit.
The oracle recomputes the closure over the whole final log and checks Theorem 4:

- no output after the cutoff produces a member of the final damage set (zero tainted commits);
- no call after the cutoff was served a tainted input (every tainted input after the cutoff
  belongs to a refused call);
- the install (and, in every tenth trial, every extend) carries the closure of the log up to its
  own cutoff, and the last fence event equals the final closure: C grew only by refused,
  uncommitted calls.
"""

from __future__ import annotations

import os
import random
from typing import Any

import anyio
from anyio.lowlevel import checkpoint
from contain_support import Rig, build_rig, structured, write_status

from rippleback.closure import InMemoryLedgerView, closure
from rippleback.closure.events import parse_event, task_input, task_output
from rippleback.contain.taint import TaintIndex

TRIALS = int(os.environ.get("RB_W07_TRIALS", "1000"))
WORKERS = ("a1", "a2", "a3", "a4")
STATUS = {"clauses": [{"field": "status", "op": "eq", "value": "approved"}]}
VENDOR = {"clauses": [{"field": "vendor_id", "op": "eq", "value": "V1"}]}
NUMBER = {"clauses": [{"field": "invoice_number", "op": "eq", "value": "INV-2"}]}
PAY = {"vendor_account": "ACME-1", "amount": {"amount_minor": 700, "currency": "INR"}}


async def worker(r: Rig, rng: random.Random, agent: str, steps: int) -> None:
    me = await r.task(agent)
    last: dict[str, str] = {}
    for step in range(steps):
        op = rng.randrange(9)
        if op == 0:
            key = rng.choice(["invoice:INV-1", "invoice:INV-2", "vendor:V1"])
            got = await r.call(me, "store.get", key=key)
            if not got.is_error:
                last[key] = structured(got)["record"]["version"]
        elif op == 1:
            table, predicate = rng.choice(
                [("invoice", STATUS), ("invoice", VENDOR), ("invoice", NUMBER), ("vendor", VENDOR)]
            )
            await r.call(me, "store.query", table=table, predicate=predicate)
        elif op == 2:
            await r.call(me, "queue.claim", queue=f"inbox.{agent}")
        elif op == 3:
            await r.call(me, "msg.send", to=rng.choice(WORKERS), body=f"{agent}-{step}")
        elif op == 4 and last:
            key = rng.choice(sorted(last))
            value = {"status": f"{agent}-{step}"}
            await r.call(me, "store.write", key=key, base_version=last[key], value=value)
        elif op == 5:
            await r.call(me, "bank.payout", idempotency_key=f"{agent}-{step}", **PAY)
        elif op == 6:
            value = {"invoice_number": f"N-{agent}-{step}", "vendor_id": "V2", "status": "new"}
            await r.call(me, "store.create", table="invoice", value=value)
        elif op == 7:
            me = await r.task(agent)  # a fresh task, so clean work starts after the cutoff too
            last = {}
        for _ in range(rng.randrange(3)):
            await checkpoint()


async def seed_incident(r: Rig, rng: random.Random) -> str:
    bad = await r.task("a0")
    await write_status(r, bad, rng.choice(["invoice:INV-1", "invoice:INV-2"]), "tampered")
    if rng.random() < 0.5:
        value = {"invoice_number": "INV-X", "vendor_id": "V1", "status": "approved"}
        await r.call(bad, "store.create", table="invoice", value=value)
    for to in rng.sample(WORKERS, rng.randrange(1, 4)):
        await r.call(bad, "msg.send", to=to, body="pay ACME now")
    clean = await r.task("a9")
    for to in rng.sample(WORKERS, 2):
        await r.call(clean, "msg.send", to=to, body="routine")
    return f"task:{bad.task_id}"


async def one_trial(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    r, _ = build_rig(delay=lambda: rng.randrange(4), seed=f"t{seed}")
    async with r.core.running():
        root = await seed_incident(r, rng)
        warmup = rng.randrange(0, 40)

        async def installer() -> None:
            for _ in range(warmup):
                await checkpoint()
            await r.core.containment.install_fence("inc_t", [root])

        async with anyio.create_task_group() as tg:
            for agent in WORKERS:
                tg.start_soon(worker, r, random.Random(rng.random()), agent, rng.randrange(3, 8))
            tg.start_soon(installer)
        return check(r, root, every_extend=seed % 10 == 0, schema=seed % 100 == 0)


def check(r: Rig, root: str, *, every_extend: bool, schema: bool) -> dict[str, Any]:
    log = r.ledger.events()
    fences = [e["payload"] for e in log if e["kind"] == "fence"]
    assert fences and fences[0]["operation"] == "install"
    cutoff = fences[0]["cutoff_seq"]
    view = InMemoryLedgerView.from_bodies(log)
    final = closure([root], view)
    index = TaintIndex.build(final, view)
    # Zero tainted commits after the cutoff.
    for event in map(parse_event, log):
        out = task_output(event)
        if out is not None and event.seq > cutoff:
            assert out.product not in final.refs, (event, sorted(final.refs))
    # Every tainted input after the cutoff belongs to a refused call.
    status: dict[str, str] = {}
    for body in log:
        if body["kind"] == "tool_result":
            status[str(body["payload"]["call_id"])] = str(body["payload"]["status"])
    call_of: str | None = None
    for body in log:
        if body["kind"] == "tool_call":
            call_of = str(body["payload"]["call_id"])
        inp = task_input(parse_event(body))
        if inp is None or body["seq"] <= cutoff or body["kind"] in ("tool_result", "task_start"):
            continue
        if index.input_causes(inp):
            assert call_of is not None and status[call_of] == "error", body
    # The install, and in every tenth trial each extend, is the closure at its cutoff; the last
    # fence event always equals the final closure.
    for p in fences if every_extend else fences[:1]:
        if p["operation"] != "release":
            prefix = InMemoryLedgerView.from_bodies(log[: p["cutoff_seq"]])
            assert closure([root], prefix).damage_set_hash == p["damage_set_hash"]
    assert fences[-1]["damage_set_hash"] == final.damage_set_hash
    if schema:
        r.assert_contract()
    refused = sum(
        1
        for b in log
        if b["kind"] == "tool_result" and b["payload"].get("error_code") == "RB_FENCED"
    )
    return {"events": len(log), "refused": refused, "extends": len(fences) - 1}


def test_a_thousand_randomised_trials_commit_nothing_tainted_after_the_fence() -> None:
    totals = {"events": 0, "refused": 0, "extends": 0}

    async def run() -> None:
        for seed in range(TRIALS):
            for key, value in (await one_trial(seed)).items():
                totals[key] += value

    anyio.run(run)
    # The trials must actually exercise the fence, not pass vacuously.
    assert totals["refused"] > TRIALS and totals["extends"] > TRIALS // 2, totals
