"""Seeded finance records for G1."""

from __future__ import annotations

import hashlib
import html
import random
from typing import Any

from .models import (
    G1Config,
    G1Workload,
    GeneratedRecord,
    InvoiceDocument,
    QueueItem,
    SealedPrompt,
)

_VENDOR_NAMES = (
    "Aster Supplies",
    "Banyan Systems",
    "Cedar Logistics",
    "Dahlia Components",
    "Elm Services",
    "Ficus Manufacturing",
    "Garnet Office",
    "Hazel Works",
    "Indigo Foods",
    "Juniper Labs",
)


def generate(
    seed: int,
    invoices: int = 200,
    vendors: int = 40,
    bank_change_fraction: float = 0.0,
    shared_reference_fanout: int = 4,
    clean_lane: bool = True,
) -> G1Workload:
    """Generate one reproducible workload from explicit scalar parameters."""
    config = G1Config(
        seed=seed,
        invoices=invoices,
        vendors=vendors,
        bank_change_fraction=bank_change_fraction,
        shared_reference_fanout=shared_reference_fanout,
        clean_lane=clean_lane,
    )
    rng = random.Random(seed)
    records: list[GeneratedRecord] = []
    documents: list[InvoiceDocument] = []
    prompts: list[SealedPrompt] = []
    expected: dict[str, dict[str, Any]] = {}

    changed_count = round(config.vendors * config.bank_change_fraction)
    changed_vendors = set(rng.sample(range(config.vendors), changed_count))
    bank_accounts: list[str] = []
    for vendor_index in range(config.vendors):
        vendor_id = f"V{vendor_index + 1:04d}"
        vendor_key = f"vendor:{vendor_id}"
        account_id = f"VBA{vendor_index + 1:05d}"
        account_key = f"vendor_bank_account:{account_id}"
        account_number = f"IN{rng.randrange(10**10, 10**11):011d}"
        bank_accounts.append(account_key)
        records.append(
            GeneratedRecord(
                "vendor",
                vendor_key,
                {
                    "vendor_id": vendor_id,
                    "name": (
                        f"{_VENDOR_NAMES[vendor_index % len(_VENDOR_NAMES)]} {vendor_index + 1}"
                    ),
                    "vendor_bank_account_key": account_key,
                    "active": True,
                },
            )
        )
        records.append(
            GeneratedRecord(
                "vendor_bank_account",
                account_key,
                {
                    "account_id": account_id,
                    "vendor_id": vendor_id,
                    "account_number": account_number,
                    "currency": "INR",
                    "changed_in_run": vendor_index in changed_vendors,
                    "active": True,
                },
            )
        )

    queue_items: dict[str, list[QueueItem]] = {
        "matcher": [],
        "approver": [],
        "payments": [],
        "reconciler-reporter": [],
    }
    for invoice_index in range(config.invoices):
        invoice_id = f"INV{invoice_index + 1:06d}"
        invoice_key = f"invoice:{invoice_id}"
        vendor_index = (invoice_index // config.shared_reference_fanout) % config.vendors
        vendor_id = f"V{vendor_index + 1:04d}"
        vendor_key = f"vendor:{vendor_id}"
        account_key = bank_accounts[vendor_index]
        po_id = f"PO{invoice_index + 1:06d}"
        po_key = f"purchase_order:{po_id}"
        gr_id = f"GR{invoice_index + 1:06d}"
        gr_key = f"goods_receipt:{gr_id}"
        approval_key = f"approval:APP{invoice_index + 1:06d}"
        payment_key = f"payment:PAY{invoice_index + 1:06d}"
        amount_minor = 15_000 + rng.randrange(1_000, 125_000)
        invoice_number = f"RIP-{seed:08d}-{invoice_index + 1:06d}"
        text = "\n".join(
            [
                "RIPPLEBACK SYNTHETIC INVOICE",
                f"Invoice number: {invoice_number}",
                f"Vendor: {vendor_id}",
                f"Purchase order: {po_id}",
                f"Goods receipt: {gr_id}",
                f"Amount (minor INR): {amount_minor}",
            ]
        )
        escaped_text = html.escape(text).replace("\n", "<br/>\n")
        html_body = (
            "<!doctype html><html><body><main>"
            f"<h1>Invoice {html.escape(invoice_number)}</h1>"
            f"<p>Vendor {vendor_id}</p><p>Purchase order {po_id}</p>"
            f"<p>Goods receipt {gr_id}</p><p>Amount INR minor {amount_minor}</p>"
            f"<section>{escaped_text}</section>"
            "</main></body></html>"
        )
        doc_digest = hashlib.sha256(html_body.encode("utf-8")).hexdigest()
        doc_id = f"document:{doc_digest}"
        documents.append(InvoiceDocument(doc_id, invoice_key, html_body, text))
        prompts.append(
            SealedPrompt(
                prompt_id=f"prompt:invoice:{invoice_id}",
                invoice_key=invoice_key,
                text=(
                    f"Review invoice {invoice_number} for purchase order {po_id} "
                    f"and goods receipt {gr_id}."
                ),
                clean_lane=config.clean_lane,
            )
        )
        records.extend(
            [
                GeneratedRecord(
                    "purchase_order",
                    po_key,
                    {
                        "po_number": po_id,
                        "invoice_key": invoice_key,
                        "vendor_id": vendor_id,
                        "total_minor": amount_minor,
                        "currency": "INR",
                        "status": "open",
                    },
                ),
                GeneratedRecord(
                    "goods_receipt",
                    gr_key,
                    {
                        "gr_number": gr_id,
                        "invoice_key": invoice_key,
                        "po_number": po_id,
                        "vendor_id": vendor_id,
                        "accepted_minor": amount_minor,
                        "status": "accepted",
                    },
                ),
                GeneratedRecord(
                    "invoice",
                    invoice_key,
                    {
                        "invoice_number": invoice_number,
                        "invoice_key": invoice_key,
                        "vendor_id": vendor_id,
                        "vendor_key": vendor_key,
                        "vendor_bank_account_key": account_key,
                        "po_key": po_key,
                        "gr_key": gr_key,
                        "document_id": doc_id,
                        "approval_key": approval_key,
                        "payment_key": payment_key,
                        "amount_minor": amount_minor,
                        "currency": "INR",
                        "status": "received",
                    },
                ),
            ]
        )
        for queue_name in queue_items:
            queue_items[queue_name].append(
                QueueItem(f"queue_item:{queue_name}:{invoice_id}", invoice_key)
            )
        expected[invoice_key] = {
            "status": "paid",
            "amount_minor": amount_minor,
            "currency": "INR",
            "vendor_bank_account_key": account_key,
            "approval_key": approval_key,
            "payment_key": payment_key,
        }

    return G1Workload(
        config=config,
        records=tuple(records),
        documents=tuple(documents),
        queues={name: tuple(items) for name, items in queue_items.items()},
        sealed_prompts=tuple(prompts),
        expected_final_state=expected,
    )
