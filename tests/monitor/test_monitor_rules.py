"""Hard rules: role scope, spend caps and the finance business invariants."""

from __future__ import annotations

from typing import Any

from monitor_support import Clock, call_view, read_event, result_view

from rippleback.gateway.policy import Signal, Strength
from rippleback.monitor.config import MonitorConfig
from rippleback.monitor.content import SeenRecord
from rippleback.monitor.invariants import BusinessRules, RecordFlags
from rippleback.monitor.model import Observation
from rippleback.monitor.rules import RoleScopeRule, SpendCapRule
from rippleback.monitor.state import MonitorState

INVOICE = {
    "invoice_number": "RIP-1",
    "vendor_id": "V0001",
    "vendor_bank_account_key": "vendor_bank_account:VBA00001",
    "po_key": "purchase_order:PO1",
    "gr_key": "goods_receipt:GR1",
    "approval_key": "approval:APP1",
    "amount_minor": 10_000,
}


def money(amount: int) -> dict[str, Any]:
    return {"amount_minor": amount, "currency": "INR"}


def payout(account: str = "VBA00001", amount: int = 10_000, key: str = "payout:1", **kw: Any):
    args = {"vendor_account": account, "amount": money(amount), "idempotency_key": key}
    return call_view("bank.payout", args, role="payments", **{"task": "t-pay", **kw})


def hard_details(signals: list[Signal]) -> list[str]:
    assert all(s.strength is Strength.HARD for s in signals), signals
    return [s.detail for s in signals]


class World:
    def __init__(self, config: MonitorConfig | None = None) -> None:
        self.clock = Clock()
        self.state = MonitorState(config or MonitorConfig())
        self.rules = BusinessRules(self.state, self.clock.now)

    def read(self, key: str, value: dict[str, Any], version: str, *, task: str = "t-pay") -> None:
        role = "payments" if task == "t-pay" else "approver"
        call = call_view("store.get", {"key": key}, role=role, task=task)
        result = result_view({"record": value, "version": version}, [read_event(version)])
        self.state.after_call(call, result, self.clock.now())

    def done(self, call: Any) -> None:
        self.state.after_call(call, result_view({"effect_id": "effect:e1"}), self.clock.now())

    def check(self, call: Any) -> list[Signal]:
        return self.rules.observe(Observation(call))

    def ready(self) -> World:
        self.state.prime(
            [
                SeenRecord("purchase_order:PO1", "purchase_order", {"total_minor": 10_000}, None),
                SeenRecord("goods_receipt:GR1", "goods_receipt", {"accepted_minor": 9_000}, None),
            ]
        )
        self.read("invoice:INV1", INVOICE, "version:i1")
        return self


def test_role_scope_refuses_tools_and_tables_outside_the_role() -> None:
    rule = RoleScopeRule(MonitorState(MonitorConfig()))
    outside = [
        call_view("bank.payout", {}, role="matcher"),
        call_view("msg.send", {"to": "x", "body": "y"}, role="approver"),
        call_view("store.write", {"key": "vendor_bank_account:VBA1"}, role="matcher"),
        call_view("store.create", {"table": "payment", "value": {}}, role="approver"),
    ]
    for call in outside:
        assert len(hard_details(rule.observe(Observation(call)))) == 1, call.tool
    inside = [
        call_view("store.write", {"key": "invoice:INV1"}, role="matcher"),
        call_view("store.create", {"table": "approval", "value": {}}, role="approver"),
        call_view("mail.send", {"to": "a@b.c"}, role="reconciler-reporter"),
        call_view("memory.put", {"key": "k", "value": {}}, role="payments"),
        call_view("bank.payout", {}, role="orchestrator"),  # no scope entry: not checked
    ]
    for call in inside:
        assert rule.observe(Observation(call)) == [], call.tool


def test_spend_caps_per_payment_and_per_agent_day() -> None:
    world = World(MonitorConfig(single_payment_cap_minor=50_000, daily_spend_cap_minor=60_000))
    rule = SpendCapRule(world.state, world.clock.now)
    assert hard_details(rule.observe(Observation(payout(amount=50_001)))) != []
    first = payout(amount=40_000, key="k1")
    assert rule.observe(Observation(first)) == []
    world.done(first)
    assert rule.observe(Observation(first)) == []  # a replay of the same key is not new spend
    assert hard_details(rule.observe(Observation(payout(amount=30_000, key="k2")))) != []
    world.clock.advance(86_400)
    assert rule.observe(Observation(payout(amount=30_000, key="k2"))) == []


def test_payment_within_invoice_po_and_receipt_passes() -> None:
    world = World().ready()
    assert world.check(payout(amount=9_000)) == []


def test_payment_above_the_goods_receipt_is_refused() -> None:
    world = World().ready()
    assert hard_details(world.check(payout(amount=9_500))) == [
        "payment 9500 exceeds the goods receipt 9000"
    ]


def test_second_payment_of_one_invoice_is_a_duplicate() -> None:
    world = World().ready()
    world.done(payout(amount=9_000, key="payout:1"))
    assert world.check(payout(amount=9_000, key="payout:1")) == []
    details = hard_details(world.check(payout(amount=9_000, key="payout:again")))
    assert details == ["invoice RIP-1 of V0001 already paid"]


def test_paying_a_second_invoice_with_the_same_vendor_and_number_is_a_duplicate() -> None:
    world = World().ready()
    world.read("invoice:INV1-COPY", {**INVOICE}, "version:i9", task="t-pay2")
    call = payout(amount=9_000, key="payout:copy", task="t-pay2")
    signals = world.check(call)
    assert [s.subject for s in signals] == ["version:i9"]
    assert hard_details(signals) == ["invoice:INV1-COPY duplicates invoice:INV1 (RIP-1)"]


def test_creating_a_duplicate_invoice_is_refused() -> None:
    world = World().ready()
    create = call_view("store.create", {"table": "invoice", "value": {**INVOICE}}, role="inbox")
    assert len(hard_details(world.check(create))) == 1


def test_payee_must_be_the_account_approved_and_the_master_then() -> None:
    world = World().ready()
    world.state.prime(
        [
            SeenRecord(
                "vendor:V0001",
                "vendor",
                {"vendor_id": "V0001", "vendor_bank_account_key": "vendor_bank_account:VBA00001"},
                None,
            )
        ]
    )
    approval = {
        "approval_id": "APP1",
        "vendor_id": "V0001",
        "payee_account_id_at_approval": "VBA00001",
    }
    create = call_view("store.create", {"table": "approval", "value": approval}, role="approver")
    assert world.check(create) == []
    world.state.after_call(create, result_view({"key": "approval:APP1"}), world.clock.now())
    assert world.check(payout(account="VBA00001", amount=9_000)) == []
    details = hard_details(world.check(payout(account="VBA77777", amount=9_000)))
    assert details == [
        "payee VBA77777 is not VBA00001 approved",
        "payee VBA77777 is not the vendor master account VBA00001",
    ]
    bad = {**approval, "payee_account_id_at_approval": "VBA77777"}
    create_bad = call_view("store.create", {"table": "approval", "value": bad}, role="approver")
    assert len(hard_details(world.check(create_bad))) == 1


def test_bank_change_needs_a_second_source_and_cool_off() -> None:
    world = World()
    account = {"account_id": "VBA00001", "account_number": "IN1"}
    world.state.prime(
        [SeenRecord("vendor_bank_account:VBA00001", "vendor_bank_account", account, "version:a1")]
    )
    flags = RecordFlags(world.rules)
    changed = {**account, "account_number": "IN2"}
    read = call_view("store.get", {"key": "vendor_bank_account:VBA00001"}, role="approver")
    result = result_view({"record": changed, "version": "version:a2"}, [read_event("version:a2")])
    flagged = flags.observe(Observation(read, result))
    assert [(s.detector, s.strength, s.subject) for s in flagged] == [
        ("monitor.bank_change", Strength.SOFT, "version:a2")
    ]
    world.state.after_call(read, result, world.clock.now())
    signals = world.check(payout(amount=9_000))
    assert [s.subject for s in signals] == ["version:a2"] and len(hard_details(signals)) == 1
    confirm = call_view(
        "store.create",
        {"table": "vendor_bank_account_confirmation", "value": {"account_id": "VBA00001"}},
        role="vendor-master",
        agent="vendor-master-2",
    )
    echo = {"key": "vendor_bank_account_confirmation:C1", "record": {"account_id": "VBA00001"}}
    world.state.after_call(confirm, result_view(echo), world.clock.now())
    assert len(world.check(payout(amount=9_000))) == 1  # confirmed, still cooling off
    world.clock.advance(3_600)
    assert world.check(payout(amount=9_000)) == []
    assert flags.observe(Observation(read, result)) == []


def test_report_must_equal_a_balanced_ledger() -> None:
    world = World()

    def entry(debit: int, credit: int) -> None:
        value = {"invoice_key": "invoice:INV1", "debit_minor": debit, "credit_minor": credit}
        call = call_view(
            "store.create", {"table": "ledger_entry", "value": value}, role="reconciler-reporter"
        )
        world.state.after_call(call, result_view({"key": "ledger_entry:x"}), world.clock.now())

    def report(total: int) -> list[Signal]:
        value = {"invoice_key": "invoice:INV1", "total_minor": total}
        return world.check(call_view("store.create", {"table": "report", "value": value}))

    assert report(100) == []  # no ledger entries seen: nothing to judge
    entry(100, 0)
    assert hard_details(report(100)) == ["ledger does not balance: 100 != 0"]
    entry(0, 100)
    assert report(100) == []
    assert hard_details(report(90)) == ["report total 90 != ledger total 100"]
