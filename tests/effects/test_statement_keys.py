"""The bank statement names each entry's idempotency key and what a compensation refers to."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from rippleback.effects import ManualClock, MockBank, Outbox


def test_statement_entries_carry_the_key_and_refund_of() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as outbox:
        outbox.submit(
            kind="bank.payout",
            payload={"vendor_account": "VA1", "amount_minor": 1000, "currency": "INR"},
            idempotency_key="t_pay1:0:1",
            hold_for=timedelta(0),
            effect_id="e_pay1",
        )
        payout = outbox.release_due()[0]
        refunded = outbox.compensate("e_pay1", "rb-comp:inc_1:1:e_pay1")
        entries = {e["entry_type"]: e for e in bank.statement()["entries"]}
        assert entries["payment"]["idempotency_key"] == "t_pay1:0:1"
        assert entries["payment"]["refund_of"] is None
        assert entries["refund"]["idempotency_key"] == "rb-comp:inc_1:1:e_pay1"
        assert entries["refund"]["refund_of"] == payout.external_ref
        assert entries["refund"]["entry_id"] == refunded.compensation_ref
