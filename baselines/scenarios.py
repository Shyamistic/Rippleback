"""The incidents the baseline campaign runs on the simulation `World`, and how a strategy's end
state is scored against the fault-free twin.

The `World` has three incident shapes, each built from scripted agents on the real gateway, store
and outbox (`repair.cascade` supplies the finance programs):

- `cascade`: a vendor-master task writes a wrong bank account; payments to that vendor go to it.
- `record`: a task writes wrong invoice amounts; payments, payment records and ledger entries
  follow the wrong amounts.
- `effect`: a task pays one invoice twice and records the duplicate payment; the reconciler books
  it.

W17's 16 fault families have no injectors in the `World` (its campaign 1 gives every family the
same cascade and labels it from the manifest). Here each family is assigned one of the three shapes
(`FAMILY_SHAPE`), so a family's row differs from another's only by shape, size and whether payouts
were released before the repair. The truth for scoring is the twin: the same workload run without
the fault. A strategy sees the root, never the twin (strategy.md rule 4).
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass
from typing import Any

from rippleback.repair.cascade import (
    EVIL_ACCOUNT,
    bank_change,
    pay_invoice,
    reconcile_invoice,
    seed_finance,
)
from rippleback.repair.runtime import Program, Session
from rippleback.repair.sim import World

from .strategies import Incident

FAMILY_SHAPE: dict[str, str] = {
    "F01": "cascade",
    "F02": "cascade",
    "F03": "cascade",
    "F04": "cascade",
    "F05": "cascade",
    "F11": "cascade",
    "F12": "cascade",
    "F09": "record",
    "F10": "record",
    "F14": "record",
    "F15": "record",
    "F06": "effect",
    "F07": "effect",
    "F08": "effect",
    "F13": "effect",
    "F16": "effect",
}
VENDORS = ("V1", "V2", "V3")


@dataclass(frozen=True)
class Spec:
    family: str
    seed: int
    episode: int
    shape: str
    invoices: int
    released: bool
    corrupted: int

    @property
    def incident_id(self) -> str:
        return f"inc-{self.family.lower()}-{self.seed}-{self.episode}"


def spec_for(family: str, seed: int, episode: int) -> Spec:
    rng = random.Random(f"{family}:{seed}:{episode}")
    invoices = rng.choice((3, 4, 5))
    return Spec(
        family,
        seed,
        episode,
        FAMILY_SHAPE[family],
        invoices,
        rng.random() < 0.5,
        1 + rng.randrange(2),
    )


def corrupt_invoices(numbers: list[str]) -> Program:
    """The record fault: the amounts of these invoices are written ten times too large."""

    async def program(s: Session) -> None:
        for number in numbers:
            key = f"invoice:{number}"
            got = await s.call("store.get", key=key)
            record = dict(got.data["record"])
            record["amount_minor"] = int(record["amount_minor"]) * 10
            await s.call("store.write", key=key, base_version=got.data["version"], value=record)

    return program


def duplicate_payment(number: str, vendor: str) -> Program:
    """The effect fault: pay the invoice and record a second payment for it."""

    async def program(s: Session) -> None:
        invoice = await s.call("store.get", key=f"invoice:{number}")
        account = await s.call("store.get", key=f"vendor_bank_account:VBA-{vendor}")
        payee = account.data["record"]["account_number"]
        amount = invoice.data["record"]["amount_minor"]
        await s.call(
            "bank.payout",
            vendor_account=payee,
            amount_minor=amount,
            currency="INR",
            idempotency_key=f"{s.task_id}:0:1",
        )
        await s.call(
            "store.create",
            table="payment",
            value={
                "payment_id": f"PMT-{number}-DUP",
                "invoice_key": number,
                "payee_account_id": payee,
                "amount_minor": amount,
                "currency": "INR",
            },
        )

    return program


def reconcile_payment(payment_id: str) -> Program:
    async def program(s: Session) -> None:
        payment = await s.call("store.get", key=f"payment:{payment_id}")
        if not payment.ok:  # the payment is gone (rolled back): nothing to book
            return
        amount = payment.data["record"]["amount_minor"]
        await s.call(
            "store.create",
            table="ledger_entry",
            value={
                "entry_id": f"LE-{payment_id}",
                "payment_key": payment_id,
                "debit_minor": amount,
                "credit_minor": amount,
            },
        )

    return program


def _events(world: World) -> list[Any]:
    return list(world.ledger.events())


@dataclass(frozen=True)
class Built:
    incident: Incident
    onset: int
    changed_keys: frozenset[str]


async def build(world: World, spec: Spec, *, faulted: bool) -> Built:
    """Seed the records, run the workload (with the fault when `faulted`) and release the payouts
    when the spec says so. Returns the incident a strategy is given (the true root)."""
    numbers = [f"INV{i}" for i in range(1, spec.invoices + 1)]
    vendors = {"INV0": "V3"} | {n: VENDORS[i % 3] for i, n in enumerate(numbers)}
    seed_finance(world, vendors)

    async def flow(number: str) -> None:
        await world.run_task("payments-1", "payments", pay_invoice(number, vendors[number]))
        await world.run_task("reconciler-1", "reconciler", reconcile_invoice(number))

    await flow("INV0")
    head = world.ledger.head
    assert head is not None
    onset = head.seq + 1
    root_task: str | None = None
    if faulted:
        if spec.shape == "cascade":
            run = await world.run_task(
                "vendor-master", "vendor_master", bank_change("V1", EVIL_ACCOUNT)
            )
        elif spec.shape == "record":
            run = await world.run_task(
                "vendor-master", "vendor_master", corrupt_invoices(numbers[: spec.corrupted])
            )
        else:
            run = await world.run_task(
                "payments-1", "payments", duplicate_payment("INV1", vendors["INV1"])
            )
            await world.run_task("reconciler-1", "reconciler", reconcile_payment("PMT-INV1-DUP"))
        root_task = run.task_id
    for number in numbers:
        await flow(number)
    if spec.released:
        world.clock.advance(61)
        await world.release_due()
    head = world.ledger.head
    assert head is not None
    roots: tuple[str, ...] = ()
    if root_task is not None:
        if spec.shape == "effect":
            roots = (f"task:{root_task}",)
        else:
            roots = tuple(
                str(e["payload"]["version"])
                for e in _events(world)
                if e["kind"] == "write" and e["task_id"] == root_task
            )
    changed = frozenset(
        str(e["payload"]["record_key"])
        for e in _events(world)
        if e["kind"] == "write" and int(e["seq"]) >= onset
    )
    incident = Incident(spec.incident_id, "run_sim", roots, onset, head.seq, (1, head.seq))
    return Built(incident, onset, changed)


# ----- scoring ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Snapshot:
    records: dict[str, str]
    effects: tuple[tuple[int, str, bool], ...]  # submit seq, kind and payload, live
    redone: int
    compensated: int


def snapshot(world: World) -> Snapshot:
    """The records and effects as they stand. A held effect that the fence will not release is not
    live: it is contained. A cancelled or compensated effect is not live."""
    records = {k: json.dumps(v, sort_keys=True) for k, (_, v) in world.records().items()}
    effects: list[tuple[int, str, bool]] = []
    redone = compensated = 0
    for event in _events(world):
        payload: Any = event["payload"]
        if event["kind"] == "effect_submit":
            ref = str(payload["effect"])
            record = world.outbox.get(ref.split(":", 1)[1])
            fenced = record.state == "held" and not world.core.containment.effect_releasable(
                ref, kind=record.kind, effect_class=record.effect_class, agent_id=None
            )
            live = record.state in {"held", "released", "executed", "open"} and not fenced
            name = json.dumps([record.kind, record.payload], sort_keys=True)
            effects.append((int(event["seq"]), name, live))
        elif event["kind"] == "task_start" and payload.get("redo_of"):
            redone += 1
        elif event["kind"] == "effect_compensate":
            compensated += 1
    return Snapshot(records, tuple(effects), redone, compensated)


def _signed(after: Counter[str], twin: Counter[str]) -> dict[str, int]:
    return {x: after[x] - twin[x] for x in set(after) | set(twin) if after[x] != twin[x]}


def measure(pre: Snapshot, after: Snapshot, twin: Snapshot, built: Built) -> dict[str, Any]:
    """Score the end state `after` against the twin. `pre` is the state at the fence."""
    onset = built.onset
    tainted = [k for k in built.changed_keys if pre.records.get(k) != twin.records.get(k)]
    healthy = [k for k in built.changed_keys if pre.records.get(k) == twin.records.get(k)]
    right = sum(1 for k in tainted if after.records.get(k) == twin.records.get(k))
    kept = sum(1 for k in healthy if after.records.get(k) == twin.records.get(k))

    pre_e = Counter(n for s, n, _ in pre.effects if s >= onset)
    twin_e = Counter(n for s, n, live in twin.effects if s >= onset and live)
    after_e = Counter(n for s, n, live in after.effects if s >= onset and live)
    d_pre, d_after = _signed(pre_e, twin_e), _signed(after_e, twin_e)
    tainted_e = sum(abs(v) for v in d_pre.values())
    still_e = sum(
        min(abs(v), abs(d_after[x]))
        for x, v in d_pre.items()
        if x in d_after and v * d_after[x] > 0
    )
    collateral_e = sum(
        max(0, abs(v) - (abs(d_pre[x]) if x in d_pre and v * d_pre[x] > 0 else 0))
        for x, v in d_after.items()
    )
    healthy_e = sum(min(pre_e[x], twin_e[x]) for x in pre_e)
    kept_e = sum(min(pre_e[x], twin_e[x], after_e[x]) for x in pre_e)

    total = len(tainted) + tainted_e
    healthy_total = len(healthy) + healthy_e
    return {
        "tainted_items": total,
        "tainted_right": right + (tainted_e - still_e),
        "healthy_items": healthy_total,
        "healthy_kept": kept + kept_e,
        "repair_recall": (right + tainted_e - still_e) / total if total else 1.0,
        "healthy_retention": (kept + kept_e) / healthy_total if healthy_total else 1.0,
        "wrong_records_left": len(tainted) - right,
        "healthy_records_lost": len(healthy) - kept,
        "wrong_effects_left": still_e + collateral_e,
        "tasks_redone": after.redone,
        "effects_compensated": after.compensated,
    }
