"""Acceptance (e) and (f): repair beside a writing clean lane, and a redo that never pays twice."""

from __future__ import annotations

import asyncio

from rippleback.repair.cascade import (
    EVIL_ACCOUNT,
    bank_change,
    reconcile_invoice,
    seed_finance,
)
from rippleback.repair.executor import repair
from rippleback.repair.model import Incident
from rippleback.repair.runtime import Session
from rippleback.repair.sim import World


async def two_payments(s: Session) -> None:
    """Pay vendor V2 (clean account), then vendor V1 (the account the fault changed)."""
    for vendor in ("V2", "V1"):
        account = await s.call("store.get", key=f"vendor_bank_account:VBA-{vendor}")
        await s.call(
            "bank.payout",
            vendor_account=account.data["record"]["account_number"],
            amount_minor=1000,
            currency="INR",
            idempotency_key=f"{s.task_id}:{vendor}",
        )
    await s.call(
        "store.create",
        table="payment",
        value={
            "payment_id": "PMT-INV1",
            "invoice_key": "INV1",
            "payee_account_id": "x",
            "amount_minor": 2000,
        },
    )


def test_a_redone_task_never_pays_twice() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            seed_finance(world, {"INV1": "V1", "INV2": "V2"})
            await world.run_task("vendor-master", "vendor_master", bank_change("V1", EVIL_ACCOUNT))
            root = next(
                str(e["payload"]["version"])  # type: ignore[index,call-overload]
                for e in world.ledger.events()
                if e["kind"] == "write"
            )
            run = await world.run_task("payments-1", "payments", two_payments)
            await world.run_task("reconciler-1", "reconciler", reconcile_invoice("INV1"))
            head = world.ledger.head
            assert head is not None
            incident = Incident("inc_f", "run", (root,), 1, head.seq, (1, head.seq))
            result = await repair(world, incident)
            submits = [
                e["payload"]  # type: ignore[index]
                for e in world.ledger.events()
                if e["kind"] == "effect_submit"
            ]
            keys = [p["idempotency_key"] for p in submits]  # type: ignore[index,call-overload]
            assert len(keys) == len(set(keys)) == 3
            original = f"{run.task_id}:V2"
            assert keys.count(original) == 1  # the clean first payout was kept, not paid again
            assert f"{run.task_id}:V1" in keys
            redo = [k for k in keys if k.startswith("rb-repair:")]
            assert redo == [f"rb-repair:inc_f:1:{run.task_id}:1"]
            held = [r.effect_id for r in world.outbox.pending()]
            assert len(held) == 2  # the clean payout and the redone one; the tainted one cancelled
            assert result.ctx.effect_repairs

    asyncio.run(scenario())


def test_repair_beside_a_clean_lane_that_keeps_writing_loses_no_clean_update() -> None:
    async def lane(world: World) -> None:
        async def writer(s: Session) -> None:
            for n in range(25):
                made = await s.call(
                    "store.create",
                    table="invoice",
                    value={"invoice_number": f"CL-{n}", "vendor_id": "V2", "status": "new"},
                )
                got = await s.call("store.get", key=f"invoice:CL-{n}")
                assert made.ok and got.ok
                await s.call(
                    "store.write",
                    key=f"invoice:CL-{n}",
                    base_version=got.data["version"],
                    value={**got.data["record"], "status": "paid"},
                )
                await asyncio.sleep(0)

        await world.run_task("clean-lane", "clean", writer)

    async def scenario() -> None:
        async with World.open() as world:
            seed_finance(world, {"INV1": "V1", "INV2": "V2"})
            await world.run_task("vendor-master", "vendor_master", bank_change("V1", EVIL_ACCOUNT))
            root = next(
                str(e["payload"]["version"])  # type: ignore[index,call-overload]
                for e in world.ledger.events()
                if e["kind"] == "write"
            )
            pay = await world.run_task("payments-1", "payments", two_payments)
            assert pay.calls
            head = world.ledger.head
            assert head is not None
            incident = Incident("inc_e", "run", (root,), 1, head.seq, (1, head.seq))
            await asyncio.gather(lane(world), repair(world, incident))
            state = world.state()
            for n in range(25):
                assert state[f"invoice:CL-{n}"]["status"] == "paid"
            assert state["vendor_bank_account:VBA-V1"]["account_number"].startswith("ACC-GOOD")

    asyncio.run(scenario())
