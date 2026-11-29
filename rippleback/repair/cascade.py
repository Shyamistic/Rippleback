"""The F05 vendor-bank cascade as scripted agents on a `World` (plan section 3.8, fixture inc_0007).

A vendor-master task changes a vendor's bank account number (the fault, a schema-valid edit). The
payments agent pays each invoice from the vendor's account record, so the payout and the payment
record carry the wrong account; the reconciler reads each payment and writes a ledger entry. A
second vendor is untouched, so its invoice is the clean lane. The programs are ordinary
deterministic scripts: given the same tool answers they make the same calls, which is what a redo
needs (`repair.runtime`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .runtime import Program, Session, TaskRun
from .sim import World

GOOD_ACCOUNT = "ACC-GOOD"
EVIL_ACCOUNT = "ACC-EVIL"


@dataclass(slots=True)
class Cascade:
    """What the scenario ran, for tests and the twin."""

    world: World
    fault: TaskRun | None
    root: str | None
    payments: dict[str, TaskRun] = field(default_factory=dict)
    ledgers: dict[str, TaskRun] = field(default_factory=dict)
    invoices: dict[str, str] = field(default_factory=dict)  # invoice number -> vendor id


def seed_finance(world: World, invoices: dict[str, str]) -> None:
    """Vendors, their bank accounts, and per invoice an approval, an order and the invoice."""
    for vendor in sorted(set(invoices.values())):
        world.seed("vendor", f"vendor:{vendor}", {"vendor_id": vendor, "name": f"Vendor {vendor}"})
        world.seed(
            "vendor_bank_account",
            f"vendor_bank_account:VBA-{vendor}",
            {
                "account_id": f"VBA-{vendor}",
                "vendor_id": vendor,
                "account_number": f"{GOOD_ACCOUNT}-{vendor}",
            },
        )
    for number, vendor in invoices.items():
        world.seed(
            "invoice",
            f"invoice:{number}",
            {"invoice_number": number, "vendor_id": vendor, "amount_minor": 420000},
        )
        world.seed(
            "purchase_order",
            f"purchase_order:PO-{number}",
            {"po_number": f"PO-{number}", "invoice_key": number, "total_minor": 500000},
        )
        world.seed(
            "approval",
            f"approval:AP-{number}",
            {
                "approval_id": f"AP-{number}",
                "invoice_key": number,
                "payee_account_id_at_approval": f"{GOOD_ACCOUNT}-{vendor}",
            },
        )


def bank_change(vendor: str, new_account: str) -> Program:
    """The vendor-master edit: read the account record, write the new account number."""

    async def program(s: Session) -> None:
        key = f"vendor_bank_account:VBA-{vendor}"
        got = await s.call("store.get", key=key)
        record = dict(got.data["record"])
        record["account_number"] = new_account
        await s.call("store.write", key=key, base_version=got.data["version"], value=record)

    return program


def pay_invoice(number: str, vendor: str) -> Program:
    """Read the invoice and the vendor's account, pay it, record the payment."""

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
                "payment_id": f"PMT-{number}",
                "invoice_key": number,
                "payee_account_id": payee,
                "amount_minor": amount,
                "currency": "INR",
            },
        )

    return program


def reconcile_invoice(number: str) -> Program:
    """Read the payment, write the balanced ledger entry for it."""

    async def program(s: Session) -> None:
        payment = await s.call("store.get", key=f"payment:PMT-{number}")
        amount = payment.data["record"]["amount_minor"]
        await s.call(
            "store.create",
            table="ledger_entry",
            value={
                "entry_id": f"LE-{number}",
                "payment_key": f"PMT-{number}",
                "debit_minor": amount,
                "credit_minor": amount,
            },
        )

    return program


async def run_cascade(
    world: World,
    *,
    invoices: dict[str, str] | None = None,
    faulty_vendor: str | None = "V1",
    seed: bool = True,
) -> Cascade:
    """Seed the finance records, then run the fault (when `faulty_vendor`), the payments and the
    reconciliations in order. Without a fault this is the twin's fault-free run."""
    invoices = invoices or {"INV1": "V1", "INV2": "V2"}
    if seed:
        seed_finance(world, invoices)
    result = Cascade(world, None, None, invoices=dict(invoices))
    if faulty_vendor is not None:
        result.fault = await world.run_task(
            "vendor-master", "vendor_master", bank_change(faulty_vendor, EVIL_ACCOUNT)
        )
        result.root = _written_version(world, result.fault.task_id)
    for number, vendor in invoices.items():
        result.payments[number] = await world.run_task(
            "payments-1", "payments", pay_invoice(number, vendor)
        )
        result.ledgers[number] = await world.run_task(
            "reconciler-1", "reconciler", reconcile_invoice(number)
        )
    return result


def _written_version(world: World, task_id: str) -> str:
    for event in world.ledger.events():
        if event["kind"] == "write" and event["task_id"] == task_id:
            payload: Any = event["payload"]
            return str(payload["version"])
    raise LookupError(f"task {task_id} wrote nothing")
