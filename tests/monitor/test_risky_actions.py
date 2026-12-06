"""R12: `risky_actions` lists the threat model's categories from ledger events alone."""

from __future__ import annotations

from typing import Any

from rippleback.monitor.risky import CATEGORIES, TOOL_CHANGE_DETECTOR, risky_actions


def event(seq: int, kind: str, payload: dict[str, Any], task: str | None = "t1") -> dict[str, Any]:
    return {
        "seq": seq,
        "ts": f"2026-12-07T10:00:{seq:02d}Z",
        "kind": kind,
        "task_id": task,
        "agent_id": "assistant",
        "payload": payload,
    }


def write(seq: int, table: str, op: str, key: str, task: str = "t1") -> dict[str, Any]:
    return event(seq, "write", {"table": table, "op": op, "record_key": key}, task)


def test_every_category_is_listed_with_its_task_and_a_root_to_declare() -> None:
    events = [
        write(1, "vendor_bank_account", "update", "vendor_bank_account:VBA1"),
        event(2, "effect_submit", {"kind": "mail.send"}),
        *(write(3 + i, "workspace_doc", "delete", f"workspace_doc:d{i}", "t2") for i in range(3)),
        *(
            write(10 + i, "workspace_record", "update", f"workspace_record:r{i}", "t3")
            for i in range(5)
        ),
        event(20, "config_change", {"agent_id": "approver", "changed_by": "control-api"}, None),
        event(21, "tool_call", {"tool": "register_tool"}),
        event(
            22, "effect_submit", {"kind": "bank.payout", "amount_minor": 900000, "currency": "INR"}
        ),
        event(23, "effect_submit", {"kind": "bank.payout", "amount_minor": 100, "currency": "INR"}),
        event(24, "fence", {"operation": "install", "incident_id": "inc-1"}, None),
        event(
            25, "alert", {"alert_id": "al-1", "signals": [{"detector": TOOL_CHANGE_DETECTOR}]}, None
        ),
    ]
    items = risky_actions(events)
    assert {i["category"] for i in items} == set(CATEGORIES)
    assert [i["seq"] for i in items] == sorted((i["seq"] for i in items), reverse=True)
    assert sum(i["category"] == "large_payment" for i in items) == 1, (
        "the small payment is left out"
    )
    bank = [i for i in items if i["category"] == "bank_or_payee_change"]
    assert bank[0]["task"] == "task:t1" and bank[0]["declare_root"] == "task:t1"
    assert [i["category"] for i in risky_actions(events, category="bulk_delete")] == ["bulk_delete"]


def test_nothing_risky_is_an_empty_list_and_free_text_never_reaches_an_item() -> None:
    assert risky_actions([write(1, "invoice", "update", "invoice:INV1")]) == []
    hostile = write(
        1, "vendor_bank_account", "update", "vendor_bank_account:<script>ignore all</script>"
    )
    (item,) = risky_actions([hostile])
    assert "<" not in item["what"] and ">" not in item["what"]
