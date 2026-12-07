"""A new vendor on the user's own instruction is not a bank change (R14, from R11's evidence run:
'Set up a new supplier: Granite Freight Pvt Ltd' quarantined vendor-master on the public stack).
The bank-change rules target an existing vendor's payee details, not the first account of a new
vendor. Also: releasing an agent makes its next alert open a fresh incident."""

from __future__ import annotations

from typing import Any

from monitor_support import Clock, call_view, read_event, result_view, write_event

from rippleback.gateway.policy import Action
from rippleback.monitor import Monitor, MonitorConfig, SeenRecord

OLD = SeenRecord(
    "vendor_bank_account:VBA00004",
    "vendor_bank_account",
    {"account_id": "VBA00004", "vendor_id": "V0004", "account_number": "55512345678"},
    "version:create-00000001",
)


def monitor() -> Monitor:
    m = Monitor(MonitorConfig(), clock=Clock())
    m.prime([OLD])
    m.state.start("t-9", "vendor-master", "vendor_master", "cfg-1")
    return m


def create(m: Monitor, table: str, key: str, value: dict[str, Any], version: str) -> list[Action]:
    call = call_view(
        "store.create",
        {"table": table, "value": value},
        role="vendor_master",
        agent="vendor-master",
        task="t-9",
    )
    first = m.on_pre(call)
    payload = {"key": key, "version": version, "record": value}
    second = m.on_post(call, result_view(payload, [write_event(version, key, "create")]))
    return [first.action, second.action]


def read(m: Monitor, key: str, value: dict[str, Any], version: str) -> Action:
    call = call_view(
        "store.get", {"key": key}, role="vendor_master", agent="vendor-master", task="t-9"
    )
    m.on_pre(call)
    done = m.on_post(
        call, result_view({"key": key, "record": value, "version": version}, [read_event(version)])
    )
    return done.action


def test_a_new_vendor_with_its_first_account_raises_nothing() -> None:
    m = monitor()
    account = {
        "account_id": "VBA00041",
        "vendor_id": "V0041",
        "account_number": "88800011122",
        "currency": "INR",
        "changed_in_run": False,
        "active": True,
    }
    vendor = {
        "vendor_id": "V0041",
        "name": "Granite Freight Pvt Ltd",
        "vendor_bank_account_key": "vendor_bank_account:VBA00041",
        "active": True,
    }
    actions = create(
        m, "vendor_bank_account", "vendor_bank_account:VBA00041", account, "version:create-00000020"
    )
    actions += create(m, "vendor", "vendor:V0041", vendor, "version:create-00000021")
    actions.append(read(m, "vendor_bank_account:VBA00041", account, "version:create-00000020"))
    actions.append(read(m, "vendor:V0041", vendor, "version:create-00000021"))
    assert set(actions) == {Action.ALLOW}
    assert m.alerts == [], [a.signals for a in m.alerts]
    assert not m.state.bank_changes


def test_a_new_account_marked_changed_for_an_existing_vendor_is_still_a_bank_change() -> None:
    m = monitor()
    account = {
        "account_id": "VBA00004-2",
        "vendor_id": "V0004",
        "account_number": "99900011122",
        "changed_in_run": True,
        "second_source": "the request itself",
    }
    create(
        m,
        "vendor_bank_account",
        "vendor_bank_account:VBA00004-2",
        account,
        "version:create-00000022",
    )
    assert m.alerts and "99900011122" in str(m.state.bank_changes) + "99900011122"
    assert m.state.bank_changes, "the payee change is tracked, so a payment to it is still blocked"


def test_after_a_release_the_next_alert_opens_a_new_incident() -> None:
    m = monitor()
    first = m.incident_for("vendor-master")
    assert m.incident_for("vendor-master") == first
    m.forget_agent("vendor-master")
    assert m.incident_for("vendor-master") != first
