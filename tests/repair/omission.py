"""An omission fault: the case where the damage set alone is not enough and rule R5(b) fires.

A faulty edit sets a flag, so the `gate` task skips creating a report. The `consumer` task asks for
the report, finds it absent and records a fallback. The consumer never read a tainted version, so
the closure leaves it out (A10 fails for an omission). Redoing the gate creates the report, its
footprint gains a record key, and the consumer, which looked for that key, joins the roots.
"""

from __future__ import annotations

from rippleback.repair.runtime import Session
from rippleback.repair.sim import World


async def set_flag(s: Session) -> None:
    got = await s.call("store.get", key="vendor:FLAG")
    record = dict(got.data["record"])
    record["skip"] = True
    await s.call("store.write", key="vendor:FLAG", base_version=got.data["version"], value=record)


async def gate(s: Session) -> None:
    flag = await s.call("store.get", key="vendor:FLAG")
    if not flag.data["record"]["skip"]:
        await s.call("store.create", table="report", value={"report_id": "R1", "body": "monthly"})


async def consumer(s: Session) -> None:
    report = await s.call("store.get", key="report:R1")
    status = "reported" if report.ok else "no_report"
    await s.call("store.create", table="invoice", value={"invoice_number": "INV-X", "s": status})


async def run_omission(world: World, *, faulty: bool = True) -> str | None:
    """Returns the faulty version when `faulty`."""
    world.seed("vendor", "vendor:FLAG", {"vendor_id": "FLAG", "skip": False})
    root = None
    if faulty:
        fault = await world.run_task("ops", "ops", set_flag)
        root = next(
            str(e["payload"]["version"])  # type: ignore[index,call-overload]
            for e in world.ledger.events()
            if e["kind"] == "write" and e["task_id"] == fault.task_id
        )
    await world.run_task("gate-1", "gate", gate)
    await world.run_task("consumer-1", "consumer", consumer)
    return root
