"""The reconciler: books the balanced ledger entries of a paid invoice.

The first half of the W05 reconciler-reporter, split off so the books and the report are two roles
with two queues (plan 3.15).
"""

from __future__ import annotations

from typing import Any, ClassVar

from .base import Assignment, ModalAgent, Refusal, exists, get_invoice, record
from .context import NetworkContext


class ReconcilerAgent(ModalAgent):
    """Book a debit and a credit entry for one paid invoice."""

    role: ClassVar[str] = "reconciler"
    queue: ClassVar[str | None] = "reconciler"
    ops: ClassVar[tuple[str, ...]] = ("book_invoice",)
    tools: ClassVar[tuple[str, ...]] = ("store.get", "store.create")
    instructions: ClassVar[str] = (
        "Book one paid invoice in the ledger. Read the invoice (status must be 'paid') and its "
        "payment (payment_key). Create two 'ledger_entry' records for the payment's "
        "amount_minor: {entry_id 'DEBIT-<invoice_number>', invoice_key, debit_minor amount, "
        "credit_minor 0, currency, kind 'expense'} and {entry_id 'CREDIT-<invoice_number>', "
        "invoice_key, debit_minor 0, credit_minor amount, currency, kind 'cash'}. Finish with "
        "status 'reconciled'. If the invoice is not paid, change nothing and finish 'refused'."
    )

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        invoice_key, invoice_response = await get_invoice(ctx, a.args["invoice"])
        invoice = record(invoice_response)
        invoice_id = str(invoice["invoice_number"])
        if a.is_step:
            if invoice.get("status") != "paid":
                raise Refusal(f"invoice {invoice_id} is {invoice.get('status')}, not paid")
            if await exists(ctx, f"ledger_entry:DEBIT-{invoice_id}"):
                return {
                    "invoice_key": invoice_key,
                    "status": "skipped",
                    "reason": "the entries are already booked",
                    "summary": f"Invoice {invoice_id} was already booked.",
                }
        payment_response = await ctx.call("store.get", {"key": str(invoice["payment_key"])})
        payment = record(payment_response)
        amount_minor = int(payment["amount_minor"])
        for entry_id, debit, credit, kind in (
            (f"DEBIT-{invoice_id}", amount_minor, 0, "expense"),
            (f"CREDIT-{invoice_id}", 0, amount_minor, "cash"),
        ):
            await ctx.call(
                "store.create",
                {
                    "table": "ledger_entry",
                    "value": {
                        "entry_id": entry_id,
                        "invoice_key": invoice_key,
                        "debit_minor": debit,
                        "credit_minor": credit,
                        "currency": payment["currency"],
                        "kind": kind,
                    },
                },
            )
        await self.complete(ctx, a, "reconciled")
        return {
            "invoice_key": invoice_key,
            "status": "reconciled",
            "summary": f"Booked invoice {invoice_id}: {amount_minor} {payment['currency']}.",
        }


Reconciler = ReconcilerAgent
