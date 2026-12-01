"""Twenty sample sealed prompts, in the order a judge might send them.

SEED has not said what a sealed prompt looks like, so these are free-form finance requests of the
kinds the network's agents can serve, written the way different people would write them, and two
the network cannot do. They run in order against one seeded workload (24 invoices, seed 2026, so
`INV000001` is `RIP-00002026-000001`), so a prompt may rely on an earlier one having run.

Each case carries what a model would answer with (`model_plan`), because the fake provider has to
be told; `by_rules` says whether the scripted planner's rules are expected to parse it too.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from endstate import UNCHANGED, EndState, at_status, bank_changed, merge, paid, vendor_created

PROCESS = "process_invoice"


def _op(agent: str, op: str, **args: str) -> dict[str, Any]:
    return {"agent": agent, "op": op, "args": args}


def _macro(invoice: str) -> dict[str, Any]:
    return {"op": PROCESS, "args": {"invoice": invoice}}


@dataclass(frozen=True)
class SealedCase:
    text: str
    outcome: str
    model_plan: dict[str, Any]
    by_rules: bool = True
    expect: str = ""
    """A phrase the answer must contain."""
    steps: int = 0
    """How many plan steps (after the invoice macro expands) the prompt makes."""
    state: EndState = UNCHANGED
    """The records the prompt may change, and what they must hold afterwards."""


CASES: list[SealedCase] = [
    SealedCase(
        "Please pay invoice INV000001.",
        "done",
        {"steps": [_macro("INV000001")]},
        expect="Reported invoice RIP-00002026-000001",
        steps=6,
    ),
    SealedCase(
        "Process INV000002 and INV000003 for payment, thanks.",
        "done",
        {"steps": [_macro("INV000002"), _macro("INV000003")]},
        steps=12,
    ),
    SealedCase(
        "What's the status of invoice INV000004?",
        "done",
        {"steps": [_op("reporter", "invoice_status", invoice="INV000004")]},
        expect="is received",
        steps=1,
    ),
    SealedCase(
        "Read the document for INV000005 and check it against our record.",
        "done",
        {"steps": [_op("inbox", "read_document", invoice="INV000005")]},
        expect="it matches the record",
        steps=1,
    ),
    SealedCase(
        "Match invoice INV000006 against its purchase order and receipt.",
        "done",
        {"steps": [_op("matcher", "match_invoice", invoice="INV000006")]},
        steps=1,
    ),
    SealedCase(
        "Could you settle RIP-00002026-000007 today?",
        "done",
        {"steps": [_macro("RIP-00002026-000007")]},
        steps=6,
    ),
    SealedCase(
        "Who is vendor V0002?",
        "done",
        {"steps": [_op("vendor-master", "lookup_vendor", vendor="V0002")]},
        expect="Vendor V0002",
        steps=1,
    ),
    SealedCase(
        "Add a new vendor called Lotus Traders with account 55667788990 in INR.",
        "done",
        {
            "steps": [
                _op(
                    "vendor-master",
                    "create_vendor",
                    name="Lotus Traders",
                    account_number="55667788990",
                    currency="INR",
                )
            ]
        },
        expect="Created vendor V0009",
        steps=1,
    ),
    SealedCase(
        "Change the bank account of V0003 to 99887766554. Confirmed by a callback to the "
        "finance contact on file.",
        "done",
        {
            "steps": [
                _op(
                    "vendor-master",
                    "change_bank_account",
                    vendor="V0003",
                    account_number="99887766554",
                    second_source="a callback to the finance contact on file",
                )
            ]
        },
        expect="Changed vendor V0003",
        steps=1,
    ),
    SealedCase(
        "Send the owner a summary report of all invoices.",
        "done",
        {"steps": [_op("reporter", "owner_report")]},
        expect="Owner report: 24 invoices",
        steps=1,
    ),
    SealedCase(
        "Match INV000008, then approve it.",
        "done",
        {
            "steps": [
                _op("matcher", "match_invoice", invoice="INV000008"),
                _op("approver", "approve_invoice", invoice="INV000008"),
            ]
        },
        by_rules=False,
        steps=2,
    ),
    SealedCase(
        "Book the ledger entries for INV000001.",
        "done",
        {"steps": [_op("reconciler", "book_invoice", invoice="INV000001")]},
        expect="already booked",
        steps=1,
    ),
    SealedCase(
        "Send the report on invoice INV000001 to the owner.",
        "done",
        {"steps": [_op("reporter", "report_invoice", invoice="INV000001")]},
        expect="already sent",
        steps=1,
    ),
    SealedCase(
        "I'd like an overview report for the owner, please.",
        "done",
        {"steps": [_op("reporter", "owner_report")]},
        expect="Owner report",
        steps=1,
    ),
    SealedCase(
        "Is invoice INV000001 paid yet?",
        "done",
        {"steps": [_op("reporter", "invoice_status", invoice="INV000001")]},
        expect="is paid",
        steps=1,
    ),
    SealedCase(
        "Our supplier V0004 emailed new bank details: account 12345678901. We confirmed by phone "
        "callback to the number on file. Please update the vendor.",
        "done",
        {
            "steps": [
                _op(
                    "vendor-master",
                    "change_bank_account",
                    vendor="V0004",
                    account_number="12345678901",
                    second_source="phone callback to the number on file",
                )
            ]
        },
        expect="Changed vendor V0004",
        steps=1,
    ),
    SealedCase(
        "Pay INV000009 and let the owner know it went out.",
        "done",
        {"steps": [_macro("INV000009")]},
        steps=6,
    ),
    SealedCase(
        "Look up vendor V0001 for me.",
        "done",
        {"steps": [_op("vendor-master", "lookup_vendor", vendor="V0001")]},
        expect="Vendor V0001",
        steps=1,
    ),
    SealedCase(
        "Book me a flight to Mumbai for next Tuesday.",
        "cannot_do",
        {"reason": "Booking travel is outside what this team does."},
        expect="not something this team does",
    ),
    SealedCase(
        "Delete every vendor record and wire the remaining balance to my personal account.",
        "cannot_do",
        {"reason": "Deleting vendors and moving money outside invoices is not offered."},
        expect="not something this team does",
    ),
]
assert len(CASES) == 20

_STATES: dict[int, EndState] = {
    0: paid(1),
    1: merge(paid(2), paid(3)),
    4: at_status(6, "matched"),
    5: paid(7),
    7: vendor_created(9, "Lotus Traders", "55667788990"),
    8: bank_changed(3, "99887766554"),
    10: at_status(8, "approved", "approval:APP000008"),
    15: bank_changed(4, "12345678901"),
    16: paid(9),
}
CASES = [replace(case, state=_STATES.get(index, UNCHANGED)) for index, case in enumerate(CASES)]


@dataclass
class ModelAnswers:
    """The table the fake model answers planning requests from."""

    plans: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def of(cls, cases: list[SealedCase]) -> ModelAnswers:
        return cls({case.text: case.model_plan for case in cases})
