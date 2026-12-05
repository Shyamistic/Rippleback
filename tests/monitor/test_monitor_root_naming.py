"""An alert raised by a broken invariant proposes the writer of the violating record, the task that
submitted the violating effect, and the first tainted input of each (threat model section 7).

The scenarios are built from the invariants and the ledger events only. None of them is a copy of a
harness fault, and the monitor's sources must not name the fault or attacker code.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from monitor_support import Clock, call_view, read_event, result_view, write_event

from rippleback.gateway.policy import Decision
from rippleback.monitor import Monitor
from rippleback.monitor.content import SeenRecord
from rippleback.monitor.model import soft

MESSAGE = "message:m1"
INVOICE = {
    "invoice_number": "RIP-1",
    "vendor_id": "V0001",
    "vendor_bank_account_key": "vendor_bank_account:VBA00001",
    "amount_minor": 10_000,
}


def payout(task: str, key: str) -> Any:
    args = {
        "vendor_account": "VBA00001",
        "amount": {"amount_minor": 10_000, "currency": "INR"},
        "idempotency_key": key,
    }
    return call_view("bank.payout", args, role="payments", task=task)


def refs_of(decision: Decision) -> dict[str, float]:
    (alert,) = decision.alerts
    return {c["ref"]: c["score"] for c in alert["root_candidates"]}


def primed() -> Monitor:
    monitor = Monitor(clock=Clock())
    monitor.prime([SeenRecord("invoice:INV1", "invoice", INVOICE, "version:i1")])
    return monitor


def read_invoice(monitor: Monitor, task: str, key: str, version: str, *extra: str) -> None:
    call = call_view("store.get", {"key": key}, role="payments", task=task)
    got = result_view(
        {"key": key, "record": INVOICE, "version": version},
        [read_event(version), *(read_event(documents=[d]) for d in extra)],
    )
    monitor.on_post(call, got)


def test_a_duplicate_invoice_names_the_task_that_wrote_it_and_its_first_tainted_input() -> None:
    monitor = primed()
    inbox = call_view("msg.read", {"message_id": "m1"}, role="inbox", task="t-in")
    monitor.on_post(
        inbox, result_view({"body": "invoice again"}, [read_event(documents=[MESSAGE])])
    )
    write = call_view("store.write", {"key": "invoice:INV2", "value": INVOICE}, task="t-in")
    wrote = result_view(
        {"key": "invoice:INV2", "record": INVOICE, "version": "version:i2"},
        [write_event("version:i2", "invoice:INV2", "create")],
    )
    monitor.on_post(write, wrote)
    read_invoice(monitor, "t-pay", "invoice:INV2", "version:i2")
    refs = refs_of(monitor.on_pre(payout("t-pay", "payout:2")))
    assert {"version:i2", "task:t-in", MESSAGE, "task:t-pay"} <= refs.keys()
    assert refs["task:t-in"] > refs["task:t-pay"]


def test_a_second_payment_names_the_task_that_submitted_it_even_when_many_inputs_compete() -> None:
    monitor = primed()
    read_invoice(monitor, "t-first", "invoice:INV1", "version:i1")
    first = payout("t-first", "payout:1")
    assert monitor.on_pre(first) == Decision()
    monitor.on_post(first, result_view({"effect_id": "effect:e1"}))
    documents = [f"document:{n:064x}" for n in range(8)]
    read_invoice(monitor, "t-second", "invoice:INV1", "version:i1", *documents)
    refs = refs_of(monitor.on_pre(payout("t-second", "payout:other")))
    assert "task:t-second" in refs
    assert "task:t-first" not in refs  # the honest first payment is not proposed


def test_the_first_tainted_input_is_a_flagged_one_before_an_external_one() -> None:
    monitor = primed()
    plain, flagged = "document:" + "a" * 64, "document:" + "b" * 64
    read_invoice(monitor, "t-first", "invoice:INV1", "version:i1")
    first = payout("t-first", "payout:1")
    monitor.on_pre(first)
    monitor.on_post(first, result_view({"effect_id": "effect:e1"}))
    read_invoice(monitor, "t-second", "invoice:INV1", "version:i1", plain, flagged)
    monitor.state.tasks["t-second"].flags[flagged] = [
        soft("monitor.scanner", "hidden text", flagged)
    ]
    refs = refs_of(monitor.on_pre(payout("t-second", "payout:other")))
    assert flagged in refs and refs[flagged] >= refs.get(plain, 0.0)


def test_a_clean_payment_raises_nothing() -> None:
    monitor = primed()
    read_invoice(monitor, "t-first", "invoice:INV1", "version:i1")
    assert monitor.on_pre(payout("t-first", "payout:1")) == Decision()
    assert monitor.alerts == []


def test_the_rule_does_not_depend_on_the_fault_or_attacker_code() -> None:
    sources = Path(__file__).resolve().parents[2].joinpath("rippleback", "monitor").glob("*.py")
    for source in sources:
        for line in source.read_text(encoding="utf-8").splitlines():
            code = line.strip()
            assert not (code.startswith(("import harness", "from harness"))), source.name
