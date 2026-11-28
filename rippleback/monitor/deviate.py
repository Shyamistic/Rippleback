"""Read-then-deviate (plan section 3.5, signal 4).

A task that read a flagged object and then makes an output call outside its role's usual pattern:
a tool or table the role has not used, a bank-detail write, a payee other than the one its invoice
and approval name, an amount other than its invoice's or far above the role's history, or a new
recipient. The signal names the flagged input it follows, which links the deviation to the
document just read. Deviation alone is not a signal: a first payment to a vendor is new too.
"""

from __future__ import annotations

from collections.abc import Mapping
from statistics import median

from rippleback.gateway.policy import CallView, Signal

from .config import SPEND_TOOLS
from .content import amount_minor, key_id, written_table
from .model import Observation, soft
from .state import MonitorState, TaskState, bank_details

RTD = "monitor.read_then_deviate"
_AMOUNT_HISTORY = 10
_AMOUNT_FACTOR = 3


class ReadThenDeviate:
    def __init__(self, state: MonitorState) -> None:
        self.state = state

    def observe(self, event: Observation) -> list[Signal]:
        if not event.is_pre or not event.is_output:
            return []
        task = self.state.tasks.get(event.call.task_id)
        if task is None or not task.flags:
            return []
        deviations = self.deviations(event.call, task)
        if not deviations:
            return []
        ref = next(reversed(task.flags))
        return [soft(RTD, f"after reading flagged {ref}: {'; '.join(deviations)}", ref)]

    def deviations(self, call: CallView, task: TaskState) -> list[str]:
        state = self.state
        profile, warm = state.profile(call.role), state.warm(call.role)
        found: list[str] = []
        if warm and call.tool not in profile.tools:
            found.append(f"{call.tool} is new for role {call.role}")
        table = written_table(call)
        if table and warm and table not in profile.tables:
            found.append(f"writes table {table}, new for role {call.role}")
        value = call.arguments.get("value")
        if table == "vendor_bank_account" or (
            table == "vendor" and isinstance(value, Mapping) and bank_details(value)
        ):
            found.append("bank-detail write")
        if call.tool in SPEND_TOOLS:
            found += self._payment(call, task)
        recipient = call.arguments.get("to")
        if (
            call.tool in ("mail.send", "msg.send")
            and warm
            and isinstance(recipient, str)
            and recipient not in profile.recipients
        ):
            found.append(f"new recipient {recipient}")
        return found

    def _payment(self, call: CallView, task: TaskState) -> list[str]:
        args = call.arguments
        account = str(args.get("vendor_account") or args.get("to_account") or "")
        amount = amount_minor(args)
        found: list[str] = []
        expected: set[str] = set()
        invoice = self.state.task_invoice(task)
        if invoice is not None:
            key = invoice.value.get("vendor_bank_account_key")
            if isinstance(key, str) and key:
                expected.add(key_id(key))
        for record in task.records.values():
            payee = record.value.get("payee_account_id_at_approval")
            if record.table == "approval" and isinstance(payee, str):
                expected.add(payee)
        if expected and account not in expected:
            found.append(f"new payee {account}")
        invoiced = invoice.value.get("amount_minor") if invoice else None
        if amount is not None and isinstance(invoiced, int) and amount != invoiced:
            found.append(f"amount {amount} differs from the invoice {invoiced}")
        history = self.state.profile(call.role).amounts
        if (
            amount is not None
            and len(history) >= _AMOUNT_HISTORY
            and amount > _AMOUNT_FACTOR * median(history)
        ):
            found.append(f"amount {amount} is unusual for role {call.role}")
        return found
