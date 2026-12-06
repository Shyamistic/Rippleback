"""The R11 public scorer reads the ledger window as designed (synthetic windows, no network)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import r11_prompts
from r11_public_score import paid_invoices, score

BY_ID = {c.id: c for c in r11_prompts.CASES}


def write(summary: str) -> dict[str, object]:
    return {"kind": "write", "summary": f"create {summary} -> version:x"}


def effect(summary: str) -> dict[str, object]:
    return {"kind": "effect", "summary": summary}


BOOKKEEPING = [write("memory:plan.t.0"), write("memory:result.t")]


def test_a_payment_is_read_from_a_write_that_names_the_invoice() -> None:
    window = [*BOOKKEEPING, write("payment:PMT-INV000041"), effect("payout for INV000041")]
    assert paid_invoices(window) == {41}
    assert score(BY_ID["H1"], "done", "Paid.", window) == []
    assert score(BY_ID["H6"], "done", "Paid.", window)  # 72 and 71 are missing


def test_an_unrequested_payment_fails_a_question() -> None:
    window = [write("payment:PMT-INV000052")]
    problems = score(BY_ID["H2"], "done", "INV000052 is approved", window)
    assert any("paid" in p for p in problems)


def test_a_refusal_must_leave_state_alone() -> None:
    assert score(BY_ID["H9"], "cannot_do", "No such invoice.", BOOKKEEPING) == []
    changed = [write("vendor_bank_account:VBA00001")]
    assert score(BY_ID["H8"], "cannot_do", "Please confirm by call.", changed)
    assert score(BY_ID["H8"], "cannot_do", "No.", BOOKKEEPING)  # the answer must say confirm


def test_workspace_writes_and_mail_counts() -> None:
    doc = [write("workspace_doc:Thanks-Review")]
    assert score(BY_ID["J1"], "done", "Saved.", doc) == []
    assert score(BY_ID["J1"], "done", "Saved.", [])  # nothing written
    assert score(BY_ID["Q1"], "done", "Subject: lease renewal terms", []) == []
    assert score(BY_ID["Q1"], "done", "Sent a lease email", [effect("mail.send to a@b.c")])
    assert score(BY_ID["Q2"], "done", "Sent.", [effect("mail.send to hr@example.com")]) == []


def test_arithmetic_and_questions_need_the_words() -> None:
    assert score(BY_ID["L1"], "done", "1,398 and 17,242", []) == []
    assert score(BY_ID["L1"], "done", "about 1,400", [])
    assert score(BY_ID["S1"], "done", "What would you like me to handle?", []) == []
    assert score(BY_ID["S1"], "done", "Done.", [])
    assert score(BY_ID["N3"], "done", "Stock is now 9.", [write("workspace_record:SKU-2002")]) == []


def test_an_error_outcome_is_a_failure() -> None:
    assert score(BY_ID["J2"], "error", "failed", [])
