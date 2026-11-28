"""Approval events from the control API (contracts revision 2, D00-49; console_api.md /approve)."""

from __future__ import annotations

import anyio
from gateway_support import http_rig

from rippleback.gateway.schema import event_errors

PLAN = "ab" * 32
GROWN = "cd" * 32
URL = "/control/v1/incidents/inc-7/approve"


def test_approval_appends_one_event_and_answers_like_console_approve() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            first = await control.post(
                URL, json={"approved_by": "operator", "damage_set_hash": PLAN}
            )
            assert first.status_code == 201
            body = first.json()
            [event] = r.of_kind("approval")
            assert event_errors(event) == []
            assert event["agent_id"] is None and event["task_id"] is None
            assert event["payload"] == {
                "approval_id": body["approval_id"],
                "incident_id": "inc-7",
                "decision": "granted",
                "scope": "plan",
                "target": None,
                "approved_by": "operator",
                "damage_set_hash": PLAN,
            }
            assert body["status"] == "approved" and body["approved_at"] == event["ts"]
            assert body["approval_event"] == {"seq": event["seq"], "hash": event["hash"]}
            head = r.ledger.head
            assert head is not None and body["ledger_head"] == {"seq": head.seq, "hash": head.hash}

            again = await control.post(
                URL, json={"approved_by": "someone", "damage_set_hash": PLAN}
            )
            assert again.status_code == 200
            assert again.json()["approval_event"] == body["approval_event"]
            assert len(r.of_kind("approval")) == 1

            grown = await control.post(
                URL, json={"approved_by": "operator", "damage_set_hash": GROWN}
            )
            assert grown.status_code == 201
            assert grown.json()["approval_event"]["seq"] > event["seq"]
            assert r.ledger.verify()

    anyio.run(run)


def test_open_item_and_refused_decisions() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            item = {
                "approved_by": "operator",
                "damage_set_hash": PLAN,
                "scope": "open_item",
                "target": "effect:e_55",
                "decision": "refused",
            }
            response = await control.post(URL, json=item)
            assert response.status_code == 201 and response.json()["status"] == "refused"
            [event] = r.of_kind("approval")
            assert event["payload"]["target"] == "effect:e_55"
            assert event["payload"]["scope"] == "open_item"
            assert event_errors(event) == []

    anyio.run(run)


def test_approval_needs_a_plan_and_valid_fields() -> None:
    async def run() -> None:
        async with http_rig() as r, r.control_client() as control:
            no_plan = await control.post(URL, json={"approved_by": "operator"})
            assert no_plan.status_code == 409 and no_plan.json()["error"] == "no_plan"
            bad = [
                {"damage_set_hash": PLAN},
                {"approved_by": "operator", "damage_set_hash": "nope"},
                {"approved_by": "operator", "damage_set_hash": PLAN, "scope": "open_item"},
                {"approved_by": "operator", "damage_set_hash": PLAN, "target": "effect:e_1"},
                {"approved_by": "operator", "damage_set_hash": PLAN, "decision": "maybe"},
                {"approved_by": "a\nb", "damage_set_hash": PLAN},
            ]
            for body in bad:
                response = await control.post(URL, json=body)
                assert response.status_code == 400, body
            bad_id = await control.post(
                "/control/v1/incidents/inc 7/approve",
                json={"approved_by": "operator", "damage_set_hash": PLAN},
            )
            assert bad_id.status_code in (400, 404)
            assert r.of_kind("approval") == []

    anyio.run(run)
