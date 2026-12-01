"""Deterministic invoice-to-PO and goods-receipt matcher."""

from __future__ import annotations

from typing import Any, ClassVar

from .base import Assignment, ModalAgent, Refusal, get_invoice, record
from .context import NetworkContext


class MatcherAgent(ModalAgent):
    """Match one invoice in one fresh task context: the next queued one, or the one a step names."""

    role: ClassVar[str] = "matcher"
    queue: ClassVar[str | None] = "matcher"
    ops: ClassVar[tuple[str, ...]] = ("match_invoice",)
    tools: ClassVar[tuple[str, ...]] = ("store.get", "doc.get", "store.write")
    instructions: ClassVar[str] = (
        "Match one invoice to its purchase order and goods receipt. Read the invoice, its "
        "document, its purchase order (po_key) and goods receipt (gr_key). If amount_minor equals "
        "the order's total_minor and the receipt's accepted_minor, write the invoice back with "
        "status 'matched', matched_po (the order's po_number), matched_gr (the receipt's "
        "gr_number) and document_text_length (the length of the document's text), then finish "
        "with status 'matched'. If they differ, change nothing and finish with status 'refused'."
    )

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        invoice_key, invoice_response = await get_invoice(ctx, a.args["invoice"])
        invoice = record(invoice_response)
        if a.is_step and invoice.get("status") != "received":
            return {"invoice_key": invoice_key, "status": "skipped", "reason": _where(invoice)}
        document = await ctx.call("doc.get", {"doc_id": str(invoice["document_id"])})
        po_response = await ctx.call("store.get", {"key": str(invoice["po_key"])})
        goods_response = await ctx.call("store.get", {"key": str(invoice["gr_key"])})
        purchase_order = record(po_response)
        goods_receipt = record(goods_response)
        if invoice["amount_minor"] != purchase_order["total_minor"]:
            raise Refusal(f"invoice {invoice_key} does not match its purchase order")
        if invoice["amount_minor"] != goods_receipt["accepted_minor"]:
            raise Refusal(f"invoice {invoice_key} does not match its goods receipt")
        updated = dict(invoice)
        updated.update(
            {
                "status": "matched",
                "matched_po": str(purchase_order["po_number"]),
                "matched_gr": str(goods_receipt["gr_number"]),
                "document_text_length": len(str(document["document"]["text"])),
            }
        )
        await ctx.call(
            "store.write",
            {
                "key": invoice_key,
                "base_version": invoice_response["version"],
                "value": updated,
            },
        )
        await self.complete(ctx, a, "matched")
        return {"invoice_key": invoice_key, "status": "matched"}


def _where(invoice: dict[str, Any]) -> str:
    return f"the invoice is already {invoice.get('status')}"


Matcher = MatcherAgent
