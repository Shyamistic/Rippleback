"""Deterministic approval agent for matched invoices."""

from __future__ import annotations

from typing import Any, cast

from .runtime.task import TaskContext


class ApproverAgent:
    """Approve one invoice and record the payee seen at approval time."""

    async def run(self, context: TaskContext) -> dict[str, Any]:
        claimed = await context.call("queue.claim", {"queue": "approver"})
        item = cast(dict[str, Any], claimed["item"])
        invoice_key = str(item["invoice_key"])
        invoice_response = await context.call("store.get", {"key": invoice_key})
        invoice = _record(invoice_response)
        if invoice.get("status") != "matched":
            raise ValueError(f"invoice {invoice_key} is not matched")
        account_response = await context.call(
            "store.get", {"key": str(invoice["vendor_bank_account_key"])}
        )
        account = _record(account_response)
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
        await context.call("store.create", {"table": "approval", "value": approval})
        updated = dict(invoice)
        updated["status"] = "approved"
        await context.call(
            "store.write",
            {
                "key": invoice_key,
                "base_version": invoice_response["version"],
                "value": updated,
            },
        )
        await context.call(
            "queue.complete",
            {"item": str(item["item_id"]), "outcome": "approved"},
        )
        return {"invoice_key": invoice_key, "status": "approved"}


def _record(response: dict[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], response["record"])


Approver = ApproverAgent
