"""W19: hold windows are configured per effect class, and the outbox applies them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from rippleback.effects import ManualClock, MockBank, Outbox
from rippleback.effects.holds import HoldConfigError, HoldPolicy

START = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
PAYOUT = {"vendor_account": "vendor-account-4", "amount_minor": 900, "currency": "USD"}
MAIL = {"to": "a@example.test", "subject": "Notice", "body": "text"}


class Mail:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, to: str, subject: str, body: str) -> str:
        self.sent.append(to)
        return f"mail-{len(self.sent)}"


def held_for(outbox: Outbox, effect_id: str) -> timedelta:
    record = outbox.get(effect_id)
    assert record.hold_until is not None
    return record.hold_until - START


def test_the_default_is_still_thirty_seconds_for_every_irreversible_effect() -> None:
    clock = ManualClock(START)
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank, mail=Mail()) as outbox:
        pay = outbox.submit(kind="bank.payout", payload=PAYOUT, idempotency_key="p1")
        mail = outbox.submit(kind="mail.send", payload=MAIL, idempotency_key="m1")
        unknown = outbox.submit(kind="vendor.api_call", payload={"x": 1}, idempotency_key="u1")
        assert [held_for(outbox, e) for e in (pay, mail, unknown)] == [timedelta(seconds=30)] * 3


def test_each_class_has_its_own_window() -> None:
    policy = HoldPolicy.from_config({"windows_s": {"pay": 60, "mail": 120, "report": 15}})
    clock = ManualClock(START)
    with (
        MockBank(clock=clock) as bank,
        Outbox(clock=clock, bank=bank, mail=Mail(), hold_policy=policy) as outbox,
    ):
        pay = outbox.submit(kind="bank.payout", payload=PAYOUT, idempotency_key="p1")
        mail = outbox.submit(kind="mail.send", payload=MAIL, idempotency_key="m1")
        report = outbox.submit(kind="report.publish", payload={"id": "r1"}, idempotency_key="r1")
        other = outbox.submit(kind="vendor.api_call", payload={"x": 1}, idempotency_key="u1")
        assert held_for(outbox, pay) == timedelta(seconds=60)
        assert held_for(outbox, mail) == timedelta(seconds=120)
        assert held_for(outbox, report) == timedelta(seconds=15)
        assert held_for(outbox, other) == timedelta(seconds=30)  # unclassified: the default
        assert outbox.hold_policy is policy


def test_a_class_window_decides_when_the_effect_is_released() -> None:
    policy = HoldPolicy.from_config({"windows_s": {"pay": 60, "mail": 10}})
    clock = ManualClock(START)
    mail = Mail()
    with (
        MockBank(clock=clock) as bank,
        Outbox(clock=clock, bank=bank, mail=mail, hold_policy=policy) as box,
    ):
        pay = box.submit(kind="bank.payout", payload=PAYOUT, idempotency_key="p1")
        note = box.submit(kind="mail.send", payload=MAIL, idempotency_key="m1")
        clock.advance(timedelta(seconds=10))
        assert [r.effect_id for r in box.release_due()] == [note]
        clock.advance(timedelta(seconds=49))
        assert box.release_due() == []
        clock.advance(timedelta(seconds=1))
        assert [r.effect_id for r in box.release_due()] == [pay]
        assert mail.sent == ["a@example.test"]


def test_an_explicit_hold_and_a_per_kind_override_still_win_over_the_class_window() -> None:
    policy = HoldPolicy.from_config({"windows_s": {"pay": 60}})
    clock = ManualClock(START)
    with (
        MockBank(clock=clock) as bank,
        Outbox(
            clock=clock, bank=bank, holds={"bank.payout": timedelta(seconds=5)}, hold_policy=policy
        ) as box,
    ):
        by_kind = box.submit(kind="bank.payout", payload=PAYOUT, idempotency_key="p1")
        explicit = box.submit(
            kind="bank.payout",
            payload={**PAYOUT, "amount_minor": 1},
            idempotency_key="p2",
            hold_for=timedelta(seconds=7),
        )
        assert held_for(box, by_kind) == timedelta(seconds=5)
        assert held_for(box, explicit) == timedelta(seconds=7)


def test_only_irreversible_effects_wait_unless_their_class_has_a_window() -> None:
    clock = ManualClock(START)
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank) as box:
        transfer = box.submit(
            kind="bank.transfer",
            payload={"from_account": "a", "to_account": "b", "amount_minor": 5, "currency": "USD"},
            idempotency_key="t1",
            effect_class="compensable",
        )
        assert held_for(box, transfer) == timedelta(0)
    policy = HoldPolicy.from_config(
        {"windows_s": {"ledger": 20}, "kinds": {"bank.transfer": "ledger"}}
    )
    with MockBank(clock=clock) as bank, Outbox(clock=clock, bank=bank, hold_policy=policy) as box:
        transfer = box.submit(
            kind="bank.transfer",
            payload={"from_account": "a", "to_account": "b", "amount_minor": 5, "currency": "USD"},
            idempotency_key="t1",
            effect_class="compensable",
        )
        assert held_for(box, transfer) == timedelta(seconds=20)


def test_the_policy_reads_json_from_the_environment() -> None:
    env = {"RB_HOLD_WINDOWS": '{"default_s": 45, "windows_s": {"pay": 90}}'}
    policy = HoldPolicy.from_env(env)
    assert policy.window_for("bank.payout", "irreversible") == timedelta(seconds=90)
    assert policy.window_for("mail.send", "irreversible") == timedelta(seconds=45)
    assert policy.describe()["windows_s"] == {"pay": 90.0}
    assert HoldPolicy.from_env({}).default == timedelta(seconds=30)


@pytest.mark.parametrize(
    "config",
    [
        {"windows_s": {"pay": -1}},
        {"windows_s": {"pay": "soon"}},
        {"windows_s": {"pay": True}},
        {"windows_s": {"pay": float("inf")}},
        {"default_s": -5},
        {"windows_s": {"typo_class": 10}},
        {"surprise": 1},
    ],
)
def test_bad_configuration_is_refused(config: dict[str, object]) -> None:
    with pytest.raises(HoldConfigError):
        HoldPolicy.from_config(config)
    with pytest.raises(HoldConfigError):
        HoldPolicy.from_env({"RB_HOLD_WINDOWS": "{not json"})
    with pytest.raises(HoldConfigError):
        HoldPolicy.from_env({"RB_HOLD_WINDOWS": "[1]"})
