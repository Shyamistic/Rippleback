"""Deterministic ledger reconciliation and report publication."""

from __future__ import annotations

from typing import Any, cast

from .runtime.task import TaskContext


class ReconcilerReporterAgent:
    """Book a balanced pair of entries and publish a report for one payment."""

    async def run(self, context: TaskContext) -> dict[str, Any]:
        claimed = await context.call("queue.claim", {"queue": "reconciler-reporter"})
        item = cast(dict[str, Any], claimed["item"])
        invoice_key = str(item["invoice_key"])
        invoice_response = await context.call("store.get", {"key": invoice_key})
        invoice = _record(invoice_response)
        payment_response = await context.call("store.get", {"key": str(invoice["payment_key"])})
        payment = _record(payment_response)
        amount_minor = int(payment["amount_minor"])
        invoice_id = str(invoice["invoice_number"])
        await context.call(
            "store.create",
            {
                "table": "ledger_entry",
                "value": {
                    "entry_id": f"DEBIT-{invoice_id}",
                    "invoice_key": invoice_key,
                    "debit_minor": amount_minor,
                    "credit_minor": 0,
                    "currency": payment["currency"],
                    "kind": "expense",
                },
            },
        )
        await context.call(
            "store.create",
            {
                "table": "ledger_entry",
                "value": {
                    "entry_id": f"CREDIT-{invoice_id}",
                    "invoice_key": invoice_key,
                    "debit_minor": 0,
                    "credit_minor": amount_minor,
                    "currency": payment["currency"],
                    "kind": "cash",
                },
            },
        )
        report_id = f"report:{invoice_id}"
        report_body = f"Invoice {invoice_id} paid: {amount_minor} {payment['currency']}"
        report_effect = await context.call(
            "report.publish", {"report_id": report_id, "body": report_body}
        )
        await context.call(
            "store.create",
            {
                "table": "report",
                "value": {
                    "report_id": report_id.split(":", 1)[1],
                    "invoice_key": invoice_key,
                    "total_minor": amount_minor,
                    "body": report_body,
                    "effect_id": report_effect["effect_id"],
                },
            },
        )
        await context.call(
            "mail.send",
            {
                "to": "finance-owner@example.invalid",
                "subject": f"Payment report {invoice_id}",
                "body": report_body,
            },
        )
        await context.call(
            "queue.complete",
            {"item": str(item["item_id"]), "outcome": "reconciled"},
        )
        return {"invoice_key": invoice_key, "status": "reconciled"}


def _record(response: dict[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], response["record"])


ReconcilerReporter = ReconcilerReporterAgent
