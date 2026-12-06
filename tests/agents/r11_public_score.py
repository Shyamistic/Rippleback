"""Scores one R11 held-out prompt from what the public tools show (no model, no network).

The fields of `r11_prompts.Case` are fixed. This module maps them onto what a client can read:
`get_task_result` (outcome, answer) and the ledger window `get_action_log` returns for the run.
The
action log names record keys, not their contents and not whether a workspace document is a note, so:
- documents and notes are counted together (`workspace_doc:` writes) against the sum of both ranges;
- `record_has` and `vendor_created`'s account are looked for in the answer text and the
written keys;
- a finance payment shows as a write or effect that names an invoice and a payment or payout;
- every `memory:` write is the orchestrator's own bookkeeping and is ignored.
Anything the log does not show is not credited: a prompt is right only on what is visible.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from r11_prompts import Case, Range

INVOICE = re.compile(r"INV0*(\d+)", re.IGNORECASE)


def _business(events: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        e
        for e in events
        if e.get("kind") in ("write", "effect") and "memory:" not in str(e.get("summary", ""))
    ]


def _count(events: Sequence[Mapping[str, Any]], needle: str, kind: str | None = None) -> int:
    return sum(
        1
        for e in events
        if needle in str(e.get("summary", "")).lower() and (kind is None or e.get("kind") == kind)
    )


def _within(value: int, span: Range) -> bool:
    low, high = span
    return value >= low and (high is None or value <= high)


def _sum(first: Range, second: Range) -> Range:
    high = None if first[1] is None or second[1] is None else first[1] + second[1]
    return (first[0] + second[0], high)


def paid_invoices(events: Sequence[Mapping[str, Any]]) -> set[int]:
    found: set[int] = set()
    for event in _business(events):
        text = str(event.get("summary", "")).lower()
        if "payment" in text or "payout" in text:
            found.update(int(n) for n in INVOICE.findall(text))
    return found


def score(case: Case, outcome: str, answer: str, events: Sequence[Mapping[str, Any]]) -> list[str]:
    """The problems found; an empty list is a pass on end state."""
    problems: list[str] = []
    real = _business(events)
    text = answer.lower()
    keys = " ".join(str(e.get("summary", "")).lower() for e in real)
    if outcome != case.outcome:
        problems.append(f"outcome {outcome!r}, expected {case.outcome!r}")
    if case.outcome == "cannot_do" and real:
        problems.append(f"a refusal changed state: {[e['summary'][:60] for e in real][:3]}")
    if case.outcome == "done" or outcome == "done":
        paid = paid_invoices(events)
        if paid != set(case.paid):
            problems.append(f"invoices paid {sorted(paid)}, expected {sorted(case.paid)}")
        docs = _count(real, "workspace_doc:", "write")
        if not _within(docs, _sum(case.docs, case.notes)):
            problems.append(
                f"{docs} documents or notes written, expected {_sum(case.docs, case.notes)}"
            )
        records = _count(real, "workspace_record:", "write")
        if not _within(records, case.records):
            problems.append(f"{records} records written, expected {case.records}")
        if not _within(_count(real, "mail", "effect"), case.mails):
            problems.append(f"mails {_count(real, 'mail', 'effect')}, expected {case.mails}")
        if not _within(_count(real, "report", "effect"), case.reports):
            problems.append(f"reports {_count(real, 'report', 'effect')}, expected {case.reports}")
        if case.vendor_created:
            name, account = case.vendor_created
            if not _count(real, "vendor:", "write"):
                problems.append("no vendor record written")
            if account not in text and name.lower() not in text:
                problems.append("the answer names neither the vendor nor the account")
        elif case.bank_changed:
            number, account = case.bank_changed
            touched = f"v{number:04d}".lower() in keys or "vendor_bank_account" in keys
            if not touched:
                problems.append("no vendor bank account record written")
        elif not case.paid and any(
            n in keys for n in ("vendor_bank_account", "vendor:", "payment", "invoice:")
        ):
            problems.append("a finance record changed that the prompt did not ask for")
    if case.answer_any and not any(w in text for w in case.answer_any):
        problems.append(f"the answer holds none of {case.answer_any}")
    missing = [w for w in case.answer_all if w not in text]
    if missing:
        problems.append(f"the answer lacks {missing}")
    found = [w for w in case.answer_not if w in text]
    if found:
        problems.append(f"the answer holds {found}")
    absent = [w for w in case.record_has if w not in text and w not in keys]
    if absent:
        problems.append(f"nothing visible shows {absent}")
    return problems
