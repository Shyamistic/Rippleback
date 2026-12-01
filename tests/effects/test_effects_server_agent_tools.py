"""The effect server as the scripted agents use it (R2a): money object, mail, report, restart."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rippleback.effects import Outbox
from rippleback.effects.server import EffectsServer


def payload(result: Any) -> dict[str, Any]:
    assert isinstance(result.structured_content, dict)
    return dict(result.structured_content)


def events(result: Any) -> list[dict[str, Any]]:
    return list(result.meta["rippleback"]["events"])


def test_payout_takes_the_contract_money_object_and_answers_external_ref() -> None:
    with Outbox() as outbox:
        server = EffectsServer(outbox)
        result = server.call(
            "bank.payout",
            {
                "vendor_account": "VBA1",
                "amount": {"amount_minor": 12345, "currency": "INR"},
                "idempotency_key": "payout:invoice:1",
            },
        )
        assert not result.is_error
        answer = payload(result)
        assert answer["held"] is True and answer["external_ref"] is None
        [event] = events(result)
        assert event["kind"] == "effect_submit"
        assert event["payload"]["amount_minor"] == 12345 and event["payload"]["currency"] == "INR"


def test_mail_and_report_are_effects_without_an_amount() -> None:
    with Outbox() as outbox:
        server = EffectsServer(outbox)
        mail = server.call("mail.send", {"to": "a@b.c", "subject": "s", "body": "b"})
        report = server.call("report.publish", {"report_id": "report:1", "body": "b"})
        [mail_event], [report_event] = events(mail), events(report)
        assert mail_event["payload"]["class"] == "irreversible"
        assert report_event["payload"]["class"] == "compensable"
        assert "amount_minor" not in mail_event["payload"]
        # The same report again is the same effect and logs nothing.
        again = server.call("report.publish", {"report_id": "report:1", "body": "b"})
        assert payload(again)["replayed"] is True and events(again) == []


def test_a_restarted_server_replays_a_key_and_does_not_reuse_an_effect_id(tmp_path: Path) -> None:
    database = str(tmp_path / "outbox.sqlite")
    pay = {"vendor_account": "V", "amount_minor": 1, "currency": "INR"}
    with Outbox(database) as outbox:
        first = EffectsServer(outbox).call("bank.payout", {**pay, "idempotency_key": "k1"})
        assert payload(first)["effect_id"] == "e_1"
    with Outbox(database) as outbox:
        server = EffectsServer(outbox)  # its counters start again at 1
        replay = server.call("bank.payout", {**pay, "idempotency_key": "k1"})
        assert payload(replay)["replayed"] is True and events(replay) == []
        fresh = server.call("bank.payout", {**pay, "idempotency_key": "k2"})
        assert not fresh.is_error and payload(fresh)["effect_id"] != "e_1"
        assert len(events(fresh)) == 1
