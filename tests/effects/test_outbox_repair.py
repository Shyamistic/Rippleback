"""R1: the outbox release gate and the refund of a released payout."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from rippleback.effects import (
    EffectConflictError,
    EffectRecord,
    ManualClock,
    MockBank,
    Outbox,
)

START = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
PAYOUT = {"vendor_account": "acct-1", "amount_minor": 420000, "currency": "INR"}


def test_release_gate_keeps_a_due_effect_held_until_the_gate_opens() -> None:
    clock = ManualClock(START)
    open_gate = False

    def gate(record: EffectRecord) -> bool:
        return open_gate

    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank, release_gate=gate) as box:
        effect = box.submit(
            kind="bank.payout",
            payload=PAYOUT,
            idempotency_key="k1",
            hold_for=timedelta(seconds=10),
        )
        clock.advance(timedelta(seconds=30))
        assert box.release_due() == []
        assert box.get(effect).held
        assert bank.statement()["entries"] == []
        open_gate = True
        assert [r.effect_id for r in box.release_due()] == [effect]
        assert len(bank.statement()["entries"]) == 1


def test_a_released_payout_is_compensated_by_a_refund_with_both_references_kept() -> None:
    clock = ManualClock(START)
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as box:
        effect = box.submit(
            kind="bank.payout", payload=PAYOUT, idempotency_key="k1", hold_for=timedelta(0)
        )
        box.release_due()
        released = box.get(effect)
        assert released.state == "executed" and released.external_ref is not None
        done = box.compensate(effect, "rb-comp:inc:1:" + effect)
        assert done.state == "compensated"
        assert done.external_ref == released.external_ref
        assert done.compensation_ref is not None
        assert box.compensate(effect, "rb-comp:inc:1:" + effect) == done
        assert sum(e["amount_minor"] for e in bank.statement()["entries"]) == 0


def test_a_held_effect_cannot_be_compensated() -> None:
    clock = ManualClock(START)
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as box:
        effect = box.submit(kind="bank.payout", payload=PAYOUT, idempotency_key="k1")
        with pytest.raises(EffectConflictError):
            box.compensate(effect)
