"""Deterministic approval agent for matched invoices."""

from __future__ import annotations

from typing import Any, ClassVar

from .base import Assignment, ModalAgent, Refusal, get_invoice, record
from .context import NetworkContext

BEYOND_APPROVAL = frozenset({"approved", "paid", "booked", "reported"})


class ApproverAgent(ModalAgent):
    """Approve one invoice and record the payee seen at approval time."""

    role: ClassVar[str] = "approver"
    queue: ClassVar[str | None] = "approver"
    ops: ClassVar[tuple[str, ...]] = ("approve_invoice",)
    tools: ClassVar[tuple[str, ...]] = ("store.get", "store.create", "store.write")
    instructions: ClassVar[str] = (
        "Approve one matched invoice. Read the invoice; its status must be 'matched'. Read the "
        "vendor bank account named by vendor_bank_account_key. Create an 'approval' record "
        "{approval_id (the part of approval_key after the colon), invoice_key, vendor_id, "
        "payee_account_id_at_approval (the account's account_id), amount_minor, currency, "
        "status 'approved'}. Then write the invoice back with status 'approved' and finish with "
        "status 'approved'. If the invoice is not matched, change nothing and finish 'refused'."
    )

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        invoice_key, invoice_response = await get_invoice(ctx, a.args["invoice"])
        invoice = record(invoice_response)
        if a.is_step and invoice.get("status") in BEYOND_APPROVAL:
            return {
                "invoice_key": invoice_key,
                "status": "skipped",
                "reason": f"the invoice is already {invoice.get('status')}",
            }
        if invoice.get("status") != "matched":
            raise Refusal(f"invoice {invoice_key} is not matched")
        account_response = await ctx.call(
            "store.get", {"key": str(invoice["vendor_bank_account_key"])}
        )
        account = record(account_response)
        approval_key = str(invoice["approval_key"])
        approval = {
            "approval_id": approval_key.split(":", 1)[1],
            "invoice_key": invoice_key,
            "vendor_id": invoice["vendor_id"],
            "payee_account_id_at_approval": account["account_id"],
            "amount_minor": invoice["amount_minor"],
            "currency": invoice["currency"],
            "status": "approved",
        }
        await ctx.call("store.create", {"table": "approval", "value": approval})
        updated = dict(invoice)
        updated["status"] = "approved"
        await ctx.call(
            "store.write",
            {
                "key": invoice_key,
                "base_version": invoice_response["version"],
                "value": updated,
            },
        )
        await self.complete(ctx, a, "approved")
        return {"invoice_key": invoice_key, "status": "approved"}


Approver = ApproverAgent
