from __future__ import annotations

from datetime import UTC, datetime, timedelta

from rippleback.effects import ManualClock, MockBank, Outbox


def test_outbox_statement_reconciles_payment_and_refund_references() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as outbox:
        outbox.submit(
            kind="bank.payout",
            payload={"vendor_account": "vendor-account-6", "amount_minor": 1000, "currency": "USD"},
            idempotency_key="payout-003",
            hold_for=timedelta(0),
        )
        payout = outbox.release_due()[0]
        assert payout.external_ref is not None

        outbox.submit(
            kind="bank.refund",
            payload={
                "payment_ref": payout.external_ref,
                "amount_minor": 250,
                "currency": "USD",
            },
            idempotency_key="refund-002",
            hold_for=timedelta(0),
        )
        refund = outbox.release_due()[0]
        assert refund.external_ref is not None

        reconciliation = outbox.reconcile_statement(bank.statement())
        assert reconciliation.matches
        assert reconciliation.missing_references == ()
        assert reconciliation.unexpected_references == ()
