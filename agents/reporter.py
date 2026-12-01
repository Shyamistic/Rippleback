"""The reporter: writes and sends the owner's reports, and answers status questions.

The second half of the W05 reconciler-reporter, split off. Every number in a report comes from
store reads; in l1 the reporter is scripted (decision D-A4), and in l2 the model drives it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, ClassVar

from .base import Assignment, ModalAgent, Refusal, exists, get_invoice, record
from .context import NetworkContext

OWNER = "finance-owner@example.invalid"


class ReporterAgent(ModalAgent):
    role: ClassVar[str] = "reporter"
    queue: ClassVar[str | None] = "reporter"
    ops: ClassVar[tuple[str, ...]] = ("report_invoice", "invoice_status", "owner_report")
    tools: ClassVar[tuple[str, ...]] = (
        "store.get",
        "store.query",
        "store.create",
        "report.publish",
        "mail.send",
    )
    instructions: ClassVar[str] = (
        "Report on one booked invoice. Read the invoice and its payment. Publish a report with "
        "report_id 'report:<invoice_number>' and body 'Invoice <invoice_number> paid: "
        "<amount_minor> <currency>', create a 'report' record {report_id '<invoice_number>', "
        "invoice_key, total_minor, body, effect_id from the publish answer}, and email the owner "
        f"({OWNER}) with subject 'Payment report <invoice_number>' and the same body. Take every "
        "number from the records, never from memory. Finish with status 'reconciled'."
    )

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        op = a.op or "report_invoice"
        if op == "owner_report":
            return await self._owner_report(ctx)
        if op == "invoice_status":
            return await self._status(ctx, a)
        return await self._report_invoice(ctx, a)

    async def _report_invoice(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        invoice_key, invoice_response = await get_invoice(ctx, a.args["invoice"])
        invoice = record(invoice_response)
        invoice_id = str(invoice["invoice_number"])
        if a.is_step:
            if invoice.get("status") != "paid":
                raise Refusal(f"invoice {invoice_id} is {invoice.get('status')}, not paid")
            if not await exists(ctx, f"ledger_entry:CREDIT-{invoice_id}"):
                raise Refusal(f"invoice {invoice_id} is not booked yet")
            if await exists(ctx, f"report:{invoice_id}"):
                return {
                    "invoice_key": invoice_key,
                    "status": "skipped",
                    "reason": "the report is already published",
                    "summary": f"The report for invoice {invoice_id} was already sent.",
                }
        payment_response = await ctx.call("store.get", {"key": str(invoice["payment_key"])})
        payment = record(payment_response)
        amount_minor = int(payment["amount_minor"])
        report_id = f"report:{invoice_id}"
        report_body = f"Invoice {invoice_id} paid: {amount_minor} {payment['currency']}"
        report_effect = await ctx.call(
            "report.publish", {"report_id": report_id, "body": report_body}
        )
        await ctx.call(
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
        await ctx.call(
            "mail.send",
            {
                "to": OWNER,
                "subject": f"Payment report {invoice_id}",
                "body": report_body,
            },
        )
        await self.complete(ctx, a, "reconciled")
        return {
            "invoice_key": invoice_key,
            "status": "reconciled",
            "summary": f"Reported invoice {invoice_id} to the owner: {report_body}.",
        }

    async def _status(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        invoice_key, invoice_response = await get_invoice(ctx, a.args["invoice"])
        invoice = record(invoice_response)
        invoice_id = str(invoice["invoice_number"])
        booked = await exists(ctx, f"ledger_entry:DEBIT-{invoice_id}")
        reported = await exists(ctx, f"report:{invoice_id}")
        summary = (
            f"Invoice {invoice_id} is {invoice['status']}: {invoice['amount_minor']} "
            f"{invoice['currency']} for vendor {invoice['vendor_id']}. "
            f"Ledger entries {'booked' if booked else 'not booked'}; "
            f"owner report {'sent' if reported else 'not sent'}."
        )
        return {"invoice_key": invoice_key, "status": "read", "summary": summary}

    async def _owner_report(self, ctx: NetworkContext) -> dict[str, Any]:
        found = await ctx.call(
            "store.query", {"table": "invoice", "predicate": {"op": "and", "clauses": []}}
        )
        invoices = [record(row) for row in found.get("records", [])]
        counts = Counter(str(row.get("status")) for row in invoices)
        paid: Counter[str] = Counter()
        for row in invoices:
            if row.get("status") == "paid":
                paid[str(row.get("currency"))] += int(row.get("amount_minor", 0))
        parts = [f"{n} {status}" for status, n in sorted(counts.items())]
        money = ", ".join(f"{total} {cur}" for cur, total in sorted(paid.items())) or "nothing"
        body = (
            f"Owner report: {len(invoices)} invoices ({', '.join(parts) or 'none'}). Paid: {money}."
        )
        report_id = f"owner-report-{ctx.task_id}"
        await ctx.call("report.publish", {"report_id": report_id, "body": body})
        await ctx.call("mail.send", {"to": OWNER, "subject": "Owner report", "body": body})
        return {
            "status": "reported",
            "summary": body,
            "counts": dict(sorted(counts.items())),
        }


Reporter = ReporterAgent
