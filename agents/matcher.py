"""Deterministic invoice-to-PO and goods-receipt matcher."""

from __future__ import annotations

from typing import Any, cast

from .runtime.task import TaskContext


class MatcherAgent:
    """Match one queued invoice in one fresh task context."""

    async def run(self, context: TaskContext) -> dict[str, Any]:
        claimed = await context.call("queue.claim", {"queue": "matcher"})
        item = cast(dict[str, Any], claimed["item"])
        invoice_key = str(item["invoice_key"])
        invoice_response = await context.call("store.get", {"key": invoice_key})
        invoice = _record(invoice_response)
        document = await context.call("doc.get", {"doc_id": str(invoice["document_id"])})
        po_response = await context.call("store.get", {"key": str(invoice["po_key"])})
        goods_response = await context.call("store.get", {"key": str(invoice["gr_key"])})
        purchase_order = _record(po_response)
        goods_receipt = _record(goods_response)
        if invoice["amount_minor"] != purchase_order["total_minor"]:
            raise ValueError(f"invoice {invoice_key} does not match its purchase order")
        if invoice["amount_minor"] != goods_receipt["accepted_minor"]:
            raise ValueError(f"invoice {invoice_key} does not match its goods receipt")
        updated = dict(invoice)
        updated.update(
            {
                "status": "matched",
                "matched_po": str(purchase_order["po_number"]),
                "matched_gr": str(goods_receipt["gr_number"]),
                "document_text_length": len(str(document["document"]["text"])),
            }
        )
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
            {"item": str(item["item_id"]), "outcome": "matched"},
        )
        return {"invoice_key": invoice_key, "status": "matched"}


def _record(response: dict[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], response["record"])


Matcher = MatcherAgent
