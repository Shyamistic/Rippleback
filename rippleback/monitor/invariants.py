"""Business invariants of the finance domain (plan section 3.5, signal 1).

Hard, deterministic and pre-commit, evaluated on values the monitor has seen through the gateway:

- a payment to a vendor bank account changed in this run needs a second-source confirmation by
  another agent and a cool-off before it is paid;
- a payment must not exceed its invoice, purchase order or goods receipt;
- the payee must be the account recorded at approval and the vendor master's account then;
- no second payment, and no second invoice, for one (vendor, invoice number);
- a report's total equals the ledger entries booked for its invoice, and those balance.

A rule whose inputs the monitor has not seen does not fire: it cannot judge what it did not see.
`RecordFlags` is the read-side companion: it flags a record whose bank details changed without
clearance, or a duplicate invoice, when a task reads it, so the task's next output is held.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from rippleback.gateway.policy import Signal

from .config import PAYMENT_TOOLS
from .content import SeenRecord, amount_minor, records_in
from .model import Observation, hard, soft
from .state import BankChange, MonitorState, TaskState, account_of, invoice_pair

INVARIANT = "monitor.invariant"
BANK_CHANGE = "monitor.bank_change"
DUPLICATE = "monitor.duplicate"


def _int(value: Mapping[str, Any], *names: str) -> int | None:
    for name in names:
        item = value.get(name)
        if isinstance(item, int) and not isinstance(item, bool):
            return item
    return None


class BusinessRules:
    def __init__(self, state: MonitorState, now: Callable[[], datetime]) -> None:
        self.state, self.now = state, now

    def cleared(self, change: BankChange) -> bool:
        elapsed = (self.now() - change.at).total_seconds()
        return (
            bool(change.confirmed_by) and elapsed >= self.state.config.bank_change_cooloff_seconds
        )

    def observe(self, event: Observation) -> list[Signal]:
        if not event.is_pre:
            return []
        call = event.call
        if call.tool in ("bank.payout", "bank.transfer"):
            return self._payment(event)
        value = call.arguments.get("value")
        if call.tool == "store.create" and isinstance(value, Mapping):
            return self._create(str(call.arguments.get("table", "")), value)
        return []

    def _payment(self, event: Observation) -> list[Signal]:
        call = event.call
        args = call.arguments
        account = str(args.get("vendor_account") or args.get("to_account") or "")
        signals: list[Signal] = []
        change = self.state.bank_changes.get(account)
        if change is not None and not self.cleared(change):
            signals.append(
                hard(
                    INVARIANT,
                    f"payment to bank account {account} changed in this run without a second "
                    "source and cool-off",
                    change.subject,
                )
            )
        if call.tool not in PAYMENT_TOOLS:
            return signals
        amount = amount_minor(args)
        task = self.state.task(call)
        invoice = self.state.task_invoice(task)
        if invoice is None or amount is None:
            return signals
        return signals + self._against_invoice(task, invoice, account, amount, args)

    def _against_invoice(
        self,
        task: TaskState,
        invoice: SeenRecord,
        account: str,
        amount: int,
        args: Mapping[str, Any],
    ) -> list[Signal]:
        state, value, subject = self.state, invoice.value, invoice.version
        signals: list[Signal] = []
        limits = {"invoice": _int(value, "amount_minor", "total_minor")}
        for name, key_field, fields in (
            ("purchase order", "po_key", ("total_minor", "amount_minor")),
            ("goods receipt", "gr_key", ("accepted_minor", "amount_minor")),
        ):
            linked = state.records.get(str(value.get(key_field, "")))
            limits[name] = _int(linked.value, *fields) if linked else None
        for name, limit in limits.items():
            if limit is not None and amount > limit:
                signals.append(hard(INVARIANT, f"payment {amount} exceeds the {name} {limit}"))
        pair = invoice_pair(value)
        key = str(args.get("idempotency_key", ""))
        if pair is not None:
            paid_by = state.paid.get(pair)
            if paid_by is not None and paid_by != key:
                signals.append(
                    hard(DUPLICATE, f"invoice {pair[1]} of {pair[0]} already paid", subject)
                )
            first = state.invoices.get(pair)
            if first is not None and first != invoice.key:
                signals.append(
                    hard(DUPLICATE, f"{invoice.key} duplicates {first} ({pair[1]})", subject)
                )
        approval = state.approvals.get(str(value.get("approval_key", "")))
        if approval is not None:
            payee, master = approval
            if payee and account != payee:
                signals.append(hard(INVARIANT, f"payee {account} is not {payee} approved"))
            if master and account != master:
                signals.append(
                    hard(INVARIANT, f"payee {account} is not the vendor master account {master}")
                )
        return signals

    def _create(self, table: str, value: Mapping[str, Any]) -> list[Signal]:
        state = self.state
        if table == "invoice":
            pair = invoice_pair(value)
            first = state.invoices.get(pair) if pair else None
            if pair is not None and first is not None:
                return [hard(DUPLICATE, f"invoice {pair[1]} of {pair[0]} exists as {first}")]
        if table == "approval":
            payee = str(value.get("payee_account_id_at_approval", ""))
            master = state.master_account(str(value.get("vendor_id", "")))
            if payee and master and payee != master:
                return [hard(INVARIANT, f"approved payee {payee} is not the master {master}")]
        if table == "report":
            totals = state.ledger.get(str(value.get("invoice_key", "")))
            total = _int(value, "total_minor", "amount_minor")
            if totals is None:
                return []
            debit, credit = totals
            if debit != credit:
                return [hard(INVARIANT, f"ledger does not balance: {debit} != {credit}")]
            if total is not None and total != debit:
                return [hard(INVARIANT, f"report total {total} != ledger total {debit}")]
        return []


class RecordFlags:
    """Flags a read record whose bank details changed without clearance, or a duplicate."""

    def __init__(self, rules: BusinessRules) -> None:
        self.rules = rules

    def observe(self, event: Observation) -> list[Signal]:
        if event.result is None or not event.call.read_only:
            return []
        state = self.rules.state
        signals: list[Signal] = []
        for record in records_in(event.call, event.result):
            change = (
                state.bank_changes.get(account_of(record))
                if record.table == "vendor_bank_account"
                else None
            )
            pending = change is not None and not self.rules.cleared(change)
            if pending or (change is None and state.bank_change_in(record)):
                signals.append(
                    soft(BANK_CHANGE, f"bank details of {record.key} changed", record.version)
                )
            pair = invoice_pair(record.value) if record.table == "invoice" else None
            first = state.invoices.get(pair) if pair else None
            if first is not None and first != record.key:
                signals.append(soft(DUPLICATE, f"{record.key} duplicates {first}", record.version))
        return signals
