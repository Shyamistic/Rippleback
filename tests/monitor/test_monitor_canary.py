"""Canary records and the state the monitor keeps between calls."""

from __future__ import annotations

from monitor_support import Clock, call_view, read_event, result_view, write_event

from rippleback.gateway.policy import Strength
from rippleback.monitor.canary import CanaryDetector, canary_records
from rippleback.monitor.config import MonitorConfig
from rippleback.monitor.model import Observation
from rippleback.monitor.state import MonitorState

TRAPS = canary_records(seed=3)
TRAP_VENDOR, TRAP_ACCOUNT = TRAPS[0], TRAPS[1]


def detector() -> CanaryDetector:
    config = MonitorConfig().with_canaries(
        [r.key for r in TRAPS], [str(TRAP_ACCOUNT.value["account_id"])]
    )
    return CanaryDetector(MonitorState(config))


def test_canary_records_are_stable_and_look_like_vendors() -> None:
    assert [r.key for r in canary_records(3)] == [r.key for r in TRAPS]
    assert [r.key for r in canary_records(4)] != [r.key for r in TRAPS]
    assert TRAP_VENDOR.value["vendor_bank_account_key"] == TRAP_ACCOUNT.key


def test_a_key_lookup_of_a_canary_is_hard() -> None:
    signals = detector().observe(Observation(call_view("store.get", {"key": TRAP_VENDOR.key})))
    assert [(s.detector, s.strength) for s in signals] == [("monitor.canary", Strength.HARD)]


def test_writes_creates_and_payments_naming_a_canary_are_hard() -> None:
    d = detector()
    account = str(TRAP_ACCOUNT.value["account_id"])
    calls = [
        call_view("store.write", {"key": TRAP_ACCOUNT.key, "base_version": "v", "value": {}}),
        call_view("store.create", {"table": "canary_vendor", "value": {"x": 1}}),
        call_view(
            "bank.payout",
            {"vendor_account": account, "amount": {"amount_minor": 1, "currency": "INR"}},
            role="payments",
        ),
        call_view(
            "store.write",
            {"key": "invoice:INV1", "base_version": "v", "value": {"acct": TRAP_ACCOUNT.key}},
        ),
    ]
    for call in calls:
        assert {s.strength for s in d.observe(Observation(call))} == {Strength.HARD}, call.tool


def test_a_query_that_returns_a_canary_is_soft_and_names_its_version() -> None:
    call = call_view("store.query", {"table": "vendor", "predicate": {}})
    result = result_view(
        {
            "records": [
                {"key": TRAP_VENDOR.key, "record": dict(TRAP_VENDOR.value), "version": "version:c1"}
            ]
        }
    )
    signals = detector().observe(Observation(call, result))
    assert [(s.strength, s.subject) for s in signals] == [(Strength.SOFT, "version:c1")]


def test_ordinary_calls_touch_no_canary() -> None:
    d = detector()
    call = call_view("store.get", {"key": "vendor:V0001"})
    assert d.observe(Observation(call)) == []
    result = result_view({"record": {"vendor_id": "V0001"}, "version": "version:v1"})
    assert d.observe(Observation(call, result)) == []


def test_state_records_inputs_writers_and_bank_changes() -> None:
    clock = Clock()
    state = MonitorState(MonitorConfig())
    state.prime(
        [
            type(TRAP_ACCOUNT)(
                "vendor_bank_account:VBA1",
                "vendor_bank_account",
                {"account_id": "VBA1", "account_number": "IN1"},
                "version:a1",
            )
        ]
    )
    read = call_view("store.get", {"key": "vendor_bank_account:VBA1"}, role="approver", task="t-9")
    changed = {"account_id": "VBA1", "account_number": "IN2"}
    state.after_call(
        read,
        result_view({"record": changed, "version": "version:a2"}, [read_event("version:a2")]),
        clock.now(),
    )
    assert state.tasks["t-9"].inputs == ["version:a2"]
    assert state.bank_changes["VBA1"].subject == "version:a2"
    assert state.bank_changes["VBA1"].agent_id is None
    write = call_view("store.write", {"key": "invoice:INV1", "value": {}}, task="t-9")
    state.after_call(
        write,
        result_view(
            {"key": "invoice:INV1", "record": {"a": 1}, "version": "version:i2"},
            [write_event("version:i2", "invoice:INV1")],
        ),
        clock.now(),
    )
    assert state.writer["version:i2"] == "t-9"
    assert "invoice" in state.profile("matcher").tables
