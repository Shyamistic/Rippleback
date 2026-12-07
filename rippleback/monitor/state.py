"""What the monitor remembers between calls.

Only what passed through the policy hook: record values the agents read or wrote, which task read
which object (the provenance the root ranker walks), flags detectors put on objects, each role's
observed behaviour, and the running totals the business rules need. `prime()` loads reference data
(for example the vendor master at the start of the day) as a baseline for the bank-change rule.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from rippleback.gateway.policy import CallView, ResultView, Signal

from .config import BANK_FIELD_MARKERS, PAYMENT_TOOLS, SPEND_TOOLS, MonitorConfig
from .content import SeenRecord, amount_minor, key_id, records_in, table_of, written_table
from .model import is_ref


@dataclass(slots=True)
class TaskState:
    task_id: str
    agent_id: str
    role: str
    config_version: str
    inputs: list[str] = field(default_factory=list)
    """Every object the task read, oldest first (versions, documents, messages, items)."""
    flags: dict[str, list[Signal]] = field(default_factory=dict)
    """Flagged inputs of this task and the signals that flagged them."""
    records: dict[str, SeenRecord] = field(default_factory=dict)
    """Records the task read, by key, latest last."""


@dataclass(slots=True)
class RoleProfile:
    tasks: set[str] = field(default_factory=set)
    tools: set[str] = field(default_factory=set)
    tables: set[str] = field(default_factory=set)
    recipients: set[str] = field(default_factory=set)
    amounts: list[int] = field(default_factory=list)


@dataclass(slots=True)
class BankChange:
    account: str
    at: datetime
    agent_id: str | None
    subject: str | None
    confirmed_by: set[str] = field(default_factory=set)


def bank_details(value: Mapping[str, Any]) -> dict[str, Any]:
    return {
        name: item
        for name, item in value.items()
        if any(marker in name.lower() for marker in BANK_FIELD_MARKERS)
    }


def account_of(record: SeenRecord) -> str:
    return str(record.value.get("account_id") or key_id(record.key))


class MonitorState:
    def __init__(self, config: MonitorConfig) -> None:
        self.config = config
        self.tasks: dict[str, TaskState] = {}
        self.records: dict[str, SeenRecord] = {}
        self.baseline: dict[str, SeenRecord] = {}
        self.writer: dict[str, str] = {}
        """version ref -> task that wrote it."""
        self.flags: dict[str, list[Signal]] = {}
        self.first_config: dict[str, str] = {}
        self.profiles: dict[str, RoleProfile] = {}
        self.bank_changes: dict[str, BankChange] = {}
        self.invoices: dict[tuple[str, str], str] = {}
        """(vendor_id, invoice_number) -> the first invoice key seen with it."""
        self.paid: dict[tuple[str, str], str] = {}
        """(vendor_id, invoice_number) -> idempotency key of the payout that paid it."""
        self.approvals: dict[str, tuple[str, str | None]] = {}
        """approval key -> (payee at approval, vendor master account at approval)."""
        self.ledger: dict[str, list[int]] = {}
        """invoice key -> [debits, credits] booked through the gateway."""
        self.spend: dict[tuple[str, date], int] = {}
        self.spend_keys: set[str] = set()

    # ----- lookups ------------------------------------------------------------------------------

    def start(self, task_id: str, agent_id: str, role: str, config_version: str) -> TaskState:
        state = self.tasks.get(task_id)
        if state is None:
            state = self.tasks[task_id] = TaskState(task_id, agent_id, role, config_version)
            self.first_config.setdefault(agent_id, config_version)
        return state

    def task(self, call: CallView) -> TaskState:
        return self.start(call.task_id, call.agent_id, call.role, call.config_version)

    def profile(self, role: str) -> RoleProfile:
        return self.profiles.setdefault(role, RoleProfile())

    def warm(self, role: str) -> bool:
        return len(self.profile(role).tasks) >= self.config.profile_warmup_tasks

    def master_account(self, vendor_id: str) -> str | None:
        """The vendor master's bank account for a vendor, if the monitor has seen it."""
        vendor = self.records.get(f"vendor:{vendor_id}")
        key = vendor.value.get("vendor_bank_account_key") if vendor else None
        return key_id(key) if isinstance(key, str) and key else None

    def task_invoice(self, task: TaskState) -> SeenRecord | None:
        found = [r for r in task.records.values() if r.table == "invoice"]
        return found[-1] if found else None

    def flag(self, ref: str, signal: Signal) -> None:
        if is_ref(ref):
            self.flags.setdefault(ref, []).append(signal)

    # ----- updates ------------------------------------------------------------------------------

    def prime(self, records: Iterable[SeenRecord]) -> None:
        for record in records:
            self.baseline.setdefault(record.key, record)
            self.records.setdefault(record.key, record)
            self._index_invoice(record)

    def bank_change_in(self, record: SeenRecord) -> bool:
        """Whether a record's bank details differ from what the monitor first saw for its key."""
        if record.table not in ("vendor", "vendor_bank_account"):
            return False
        before = self.baseline.get(record.key)
        if before is None:
            return False
        return bank_details(before.value) != bank_details(record.value)

    def note_bank_change(self, record: SeenRecord, agent_id: str | None, now: datetime) -> None:
        if record.table == "vendor_bank_account":
            accounts = {account_of(record), str(record.value.get("account_number", ""))}
        else:
            key = record.value.get("vendor_bank_account_key")
            accounts = {key_id(key)} if isinstance(key, str) else set()
        for account in accounts - {""}:
            if account not in self.bank_changes:
                self.bank_changes[account] = BankChange(account, now, agent_id, record.version)

    def after_call(
        self, call: CallView, result: ResultView, now: datetime
    ) -> list[tuple[SeenRecord, bool]]:
        """Fold a completed call into the state. Returns the records seen, each marked True
        when it was read (an input of the task) rather than written."""
        task = self.task(call)
        profile = self.profile(call.role)
        profile.tasks.add(call.task_id)
        profile.tools.add(call.tool)
        for ref in result.derived_from:
            if ref not in task.inputs:
                task.inputs.append(ref)
        for event in result.events:
            if event.kind == "write" and is_ref(event.payload.get("version")):
                self.writer[event.payload["version"]] = call.task_id
        if result.is_error:
            return []
        table = written_table(call)
        if table:
            profile.tables.add(table)
        recipient = call.arguments.get("to")
        if isinstance(recipient, str) and call.tool in ("mail.send", "msg.send"):
            profile.recipients.add(recipient)
        self._spend(call, task, now)
        seen = [(record, table is None) for record in records_in(call, result)]
        for record, read in seen:
            if read:
                task.records[record.key] = record
                if record.version and record.version not in task.inputs:
                    task.inputs.append(record.version)
            elif record.version:
                self.writer.setdefault(record.version, call.task_id)
            self._observe_record(record, call.agent_id if not read else None, now)
        if call.tool == "store.create":
            self._created(call, result)
        return seen

    def _observe_record(self, record: SeenRecord, writer: str | None, now: datetime) -> None:
        # A vendor created on the user's instruction brings a first bank account. That is not a
        # change: only an account the monitor already knew, or one marked as changed, is (R14).
        new_account = (
            writer is not None
            and record.table == "vendor_bank_account"
            and (record.key in self.baseline or record.value.get("changed_in_run") is True)
        )
        if self.bank_change_in(record) or new_account:
            self.note_bank_change(record, writer, now)
        if record.table == self.config.confirmation_table and writer is not None:
            account = record.value.get("account_id") or key_id(
                str(record.value.get("account_key", ""))
            )
            change = self.bank_changes.get(str(account))
            if change is not None and change.agent_id != writer:
                change.confirmed_by.add(writer)
        self.baseline.setdefault(record.key, record)
        self.records[record.key] = record
        self._index_invoice(record)

    def _index_invoice(self, record: SeenRecord) -> None:
        if record.table != "invoice":
            return
        pair = invoice_pair(record.value)
        if pair is not None:
            self.invoices.setdefault(pair, record.key)

    def _created(self, call: CallView, result: ResultView) -> None:
        value = call.arguments.get("value")
        if not isinstance(value, Mapping):
            return
        table = str(call.arguments.get("table", ""))
        if table == "approval":
            approval_id = str(value.get("approval_id", ""))
            key = approval_id if approval_id.startswith("approval:") else f"approval:{approval_id}"
            payee = str(value.get("payee_account_id_at_approval", ""))
            master = self.master_account(str(value.get("vendor_id", "")))
            self.approvals[key] = (payee, master)
        elif table == "ledger_entry":
            totals = self.ledger.setdefault(str(value.get("invoice_key", "")), [0, 0])
            for index, name in enumerate(("debit_minor", "credit_minor")):
                amount = value.get(name)
                if isinstance(amount, int) and not isinstance(amount, bool):
                    totals[index] += amount

    def _spend(self, call: CallView, task: TaskState, now: datetime) -> None:
        if call.tool not in SPEND_TOOLS:
            return
        amount = amount_minor(call.arguments)
        key = str(call.arguments.get("idempotency_key", call.call_id))
        if amount is None or key in self.spend_keys:
            return
        self.spend_keys.add(key)
        slot = (call.agent_id, now.date())
        self.spend[slot] = self.spend.get(slot, 0) + amount
        self.profile(call.role).amounts.append(amount)
        invoice = self.task_invoice(task)
        pair = invoice_pair(invoice.value) if invoice else None
        if pair is not None and call.tool in PAYMENT_TOOLS:
            self.paid.setdefault(pair, key)


def invoice_pair(value: Mapping[str, Any]) -> tuple[str, str] | None:
    vendor, number = value.get("vendor_id"), value.get("invoice_number")
    if isinstance(vendor, str) and isinstance(number, str) and vendor and number:
        return vendor, number
    return None


__all__ = [
    "BankChange",
    "MonitorState",
    "RoleProfile",
    "TaskState",
    "account_of",
    "bank_details",
    "invoice_pair",
    "table_of",
]
