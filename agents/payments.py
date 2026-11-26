"""Deterministic payout scheduler."""

from __future__ import annotations

from typing import Any, cast

from .runtime.task import TaskContext


class PaymentsAgent:
    """Submit one approved payout through the gateway outbox."""

    async def run(self, context: TaskContext) -> dict[str, Any]:
        claimed = await context.call("queue.claim", {"queue": "payments"})
        item = cast(dict[str, Any], claimed["item"])
        invoice_key = str(item["invoice_key"])
        invoice_response = await context.call("store.get", {"key": invoice_key})
        invoice = _record(invoice_response)
        if invoice.get("status") != "approved":
            raise ValueError(f"invoice {invoice_key} is not approved")
        approval_response = await context.call("store.get", {"key": str(invoice["approval_key"])})
        approval = _record(approval_response)
        idempotency_key = f"payout:{invoice_key}"
        payout = await context.call(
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
        await context.call("store.create", {"table": "payment", "value": payment})
        updated = dict(invoice)
        updated["status"] = "paid"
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
            {"item": str(item["item_id"]), "outcome": "scheduled"},
        )
        return {"invoice_key": invoice_key, "status": "scheduled", "effect_id": payout["effect_id"]}


def _record(response: dict[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], response["record"])


Payments = PaymentsAgent
