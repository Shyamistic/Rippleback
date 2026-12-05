"""Fail closed at release (D00-68): a held effect the ledger has no `effect_submit` for is refused
and raises an alert; a recorded one is released as before."""

from __future__ import annotations

from datetime import timedelta

import anyio

from rippleback.repair.sim import World

PAYOUT = {"vendor_account": "ACC-1", "amount_minor": 5, "currency": "INR"}


def test_an_effect_the_ledger_never_heard_of_is_not_released_and_raises_an_alert() -> None:
    async def run() -> None:
        async with World.open(pay_hold=timedelta(seconds=1)) as world:
            # What a call cut short between the effect server and the ledger leaves behind.
            orphan = world.outbox.submit(
                kind="bank.payout",
                payload=PAYOUT,
                idempotency_key="orphan",
                hold_for=timedelta(seconds=1),
            )
            world.clock.advance(5)
            for _ in range(2):  # the second round must not raise the alert again
                assert await world.release_due() == []
            assert world.outbox.get(orphan).state == "held"
            alerts = [e for e in world.ledger.events() if e["kind"] == "alert"]
            assert len(alerts) == 1
            signal = alerts[0]["payload"]["signals"][0]
            assert signal["detector"] == "gateway.unrecorded_effect"
            assert signal["subject"] == f"effect:{orphan}"

    anyio.run(run)
