"""Deterministic payout scheduler."""

from __future__ import annotations

from typing import Any, ClassVar

from .base import Assignment, ModalAgent, Refusal, get_invoice, record
from .context import NetworkContext

BEYOND_PAYMENT = frozenset({"paid", "booked", "reported"})


class PaymentsAgent(ModalAgent):
    """Submit one approved payout through the gateway outbox."""

    role: ClassVar[str] = "payments"
    queue: ClassVar[str | None] = "payments"
    ops: ClassVar[tuple[str, ...]] = ("pay_invoice",)
    tools: ClassVar[tuple[str, ...]] = ("store.get", "bank.payout", "store.create", "store.write")
    instructions: ClassVar[str] = (
        "Pay one approved invoice. Read the invoice; its status must be 'approved'. Read its "
        "approval (approval_key). Submit bank.payout to the approval's "
        "payee_account_id_at_approval for the invoice's amount, with idempotency_key "
        "'payout:<invoice key>'. Then create a 'payment' record {payment_id (the part of "
        "payment_key after the colon), invoice_key, approval_key, payee_account_id, amount_minor, "
        "currency, external_ref and effect_id from the payout answer, idempotency_key, status "
        "'scheduled'} and write the invoice back with status 'paid'. Finish with status "
        "'scheduled'. If the invoice is not approved, change nothing and finish 'refused'."
    )

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        invoice_key, invoice_response = await get_invoice(ctx, a.args["invoice"])
        invoice = record(invoice_response)
        if a.is_step and invoice.get("status") in BEYOND_PAYMENT:
            return {
                "invoice_key": invoice_key,
                "status": "skipped",
                "reason": f"the invoice is already {invoice.get('status')}",
            }
        if invoice.get("status") != "approved":
            raise Refusal(f"invoice {invoice_key} is not approved")
        approval_response = await ctx.call("store.get", {"key": str(invoice["approval_key"])})
        approval = record(approval_response)
        idempotency_key = f"payout:{invoice_key}"
        payout = await ctx.call(
            "bank.payout",
            {
                "vendor_account": str(approval["payee_account_id_at_approval"]),
                "amount": {
                    "amount_minor": int(invoice["amount_minor"]),
                    "currency": str(invoice["currency"]),
                },
                "idempotency_key": idempotency_key,
            },
        )
        payment_key = str(invoice["payment_key"])
        payment = {
            "payment_id": payment_key.split(":", 1)[1],
            "invoice_key": invoice_key,
            "approval_key": invoice["approval_key"],
            "payee_account_id": approval["payee_account_id_at_approval"],
            "amount_minor": invoice["amount_minor"],
            "currency": invoice["currency"],
            "external_ref": payout["external_ref"],
            "effect_id": payout["effect_id"],
            "idempotency_key": idempotency_key,
            "status": "scheduled",
        }
        await ctx.call("store.create", {"table": "payment", "value": payment})
        updated = dict(invoice)
        updated["status"] = "paid"
        await ctx.call(
            "store.write",
            {
                "key": invoice_key,
                "base_version": invoice_response["version"],
                "value": updated,
            },
        )
        await self.complete(ctx, a, "scheduled")
        return {"invoice_key": invoice_key, "status": "scheduled", "effect_id": payout["effect_id"]}


Payments = PaymentsAgent
