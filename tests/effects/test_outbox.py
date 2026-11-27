from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from rippleback.effects import Effect, EffectValidationError, ManualClock, MockBank, Outbox


class RecordingMail:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return f"mail-{len(self.sent)}"


def test_cancel_during_hold_never_calls_mail_sink() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    mail = RecordingMail()
    with Outbox(clock=clock, mail=mail) as outbox:
        effect = outbox.submit(
            Effect(
                kind="mail.send",
                payload={"to": "recipient@example.test", "subject": "Notice", "body": "body"},
                idempotency_key="mail-001",
                hold_for=timedelta(minutes=1),
            )
        )
        cancelled = outbox.cancel(effect)
        clock.advance(timedelta(minutes=2))

        assert cancelled.cancelled
        assert outbox.release_due() == []
        assert mail.sent == []
        assert [entry["event"] for entry in outbox.outbox_log()] == [
            "effect_submit",
            "effect_cancelled",
        ]


def test_release_due_dispatches_bank_and_reconciles_statement() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as outbox:
        submitted = outbox.submit(
            kind="bank.payout",
            payload={"vendor_account": "vendor-account-4", "amount_minor": 900, "currency": "USD"},
            idempotency_key="payout-001",
            hold_for=timedelta(minutes=1),
        )
        assert outbox.release_due() == []

        clock.advance(timedelta(minutes=1))
        released = outbox.release_due()
        assert len(released) == 1
        assert released[0].state == "executed"
        assert released[0].external_ref is not None

        statement = bank.statement()
        reconciliation = outbox.reconcile_statement(statement)
        assert reconciliation.matches
        assert reconciliation.missing_references == ()
        assert any(
            event["event"] == "effect_release" and event["detail"]["outcome"] == "executed"
            for event in outbox.outbox_log()
        )
        assert submitted == released[0].effect_id


def test_submit_is_idempotent_and_does_not_duplicate_effects() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with Outbox(clock=clock) as outbox:
        request = Effect(
            kind="local.noop",
            payload={"value": 1},
            idempotency_key="effect-001",
            effect_class="none",
            hold_for=timedelta(0),
        )
        first = outbox.submit(request)
        second = outbox.submit(request)
        assert first == second
        equivalent = outbox.submit(
            Effect(
                kind="local.noop",
                payload={"value": 1.0},
                idempotency_key="effect-001",
                effect_class="none",
                hold_for=timedelta(0),
            )
        )
        assert equivalent == first
        assert len(outbox.pending()) == 1
        released = outbox.release_due()
        assert [record.state for record in released] == ["executed"]


def test_compensable_transfer_reverses_and_reconciles() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as outbox:
        effect_id = outbox.submit(
            kind="bank.transfer",
            payload={
                "from": "ledger",
                "to": "reserve",
                "amount": 750,
                "currency": "USD",
            },
            idempotency_key="transfer-002",
            effect_class="compensable",
            hold_for=timedelta(0),
        )
        transfer = outbox.release_due()[0]
        assert transfer.state == "executed"
        assert transfer.external_ref is not None

        compensated = outbox.compensate(effect_id)
        assert compensated.state == "compensated"
        assert compensated.compensation_ref is not None
        assert outbox.compensate(effect_id) == compensated

        reconciliation = outbox.reconcile_statement(bank.statement())
        assert reconciliation.matches
        assert reconciliation.missing_references == ()
        assert reconciliation.unexpected_references == ()
        assert [entry["event"] for entry in outbox.outbox_log()] == [
            "effect_submit",
            "effect_release",
            "effect_compensate",
        ]


def test_statement_reconciliation_reports_a_missing_reference() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as outbox:
        outbox.submit(
            kind="bank.payout",
            payload={"vendor_account": "vendor-account-5", "amount_minor": 100, "currency": "USD"},
            idempotency_key="payout-002",
            hold_for=timedelta(0),
        )
        outbox.release_due()
        statement: dict[str, Any] = {"entries": []}
        reconciliation = outbox.reconcile_statement(statement)
        assert not reconciliation.matches
        assert len(reconciliation.missing_references) == 1


def test_money_effect_without_currency_is_refused_at_submission() -> None:
    clock = ManualClock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as outbox:
        with pytest.raises(EffectValidationError):
            outbox.submit(
                kind="bank.transfer",
                payload={"from": "ledger", "to": "reserve", "amount_minor": 750},
                idempotency_key="transfer-005",
                effect_class="compensable",
                hold_for=timedelta(0),
            )
        assert outbox.release_due() == []
