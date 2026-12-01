"""Scoring a sealed prompt on its end state, not only on how it ended.

A prompt's expected end state says which records may change or appear (`allowed`, as key
prefixes) and what some of them must hold afterwards (`must`, a record key and a subset of its
fields). Any change outside `allowed` is a failure, so "pay INV000010" that also touches another
invoice fails, and so does a "cannot do" that wrote something.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

Records = dict[str, dict[str, Any]]


def flatten(snapshot: dict[str, dict[str, dict[str, Any]]]) -> Records:
    return {key: value for table in snapshot.values() for key, value in table.items()}


@dataclass(frozen=True)
class EndState:
    allowed: tuple[str, ...] = ()
    must: tuple[tuple[str, dict[str, Any]], ...] = ()

    def score(self, before: Records, after: Records) -> list[str]:
        problems: list[str] = []
        for key in sorted(set(before) | set(after)):
            if before.get(key) != after.get(key) and not key.startswith(self.allowed):
                problems.append(f"unexpected change to {key}")
        for key, fields in self.must:
            record = after.get(key)
            if record is None:
                problems.append(f"missing {key}")
                continue
            for name, want in fields.items():
                if record.get(name) != want:
                    problems.append(f"{key}.{name} is {record.get(name)!r}, expected {want!r}")
        return problems


UNCHANGED = EndState()
SEED = "00002026"


def paid(n: int) -> EndState:
    """Invoice `n` went through the whole flow."""
    ref = f"RIP-{SEED}-{n:06d}"
    return EndState(
        allowed=(
            f"invoice:INV{n:06d}",
            f"approval:APP{n:06d}",
            f"payment:PAY{n:06d}",
            f"ledger_entry:DEBIT-{ref}",
            f"ledger_entry:CREDIT-{ref}",
            f"report:{ref}",
        ),
        must=((f"invoice:INV{n:06d}", {"status": "paid"}),),
    )


def merge(*states: EndState) -> EndState:
    return EndState(
        tuple(a for s in states for a in s.allowed), tuple(m for s in states for m in s.must)
    )


def at_status(n: int, status: str, *extra: str) -> EndState:
    """Invoice `n` reached `status` and only its own records moved."""
    return EndState(
        allowed=(f"invoice:INV{n:06d}", *extra),
        must=((f"invoice:INV{n:06d}", {"status": status}),),
    )


def bank_changed(vendor: int, account: str, generation: int = 2) -> EndState:
    old = f"vendor_bank_account:VBA{vendor:05d}"
    new = f"{old}-{generation}"
    return EndState(
        allowed=(f"vendor:V{vendor:04d}", old),
        must=(
            (old, {"active": False}),
            (new, {"account_number": account, "active": True, "changed_in_run": True}),
            (f"vendor:V{vendor:04d}", {"vendor_bank_account_key": new}),
        ),
    )


def vendor_created(vendor: int, name: str, account: str) -> EndState:
    return EndState(
        allowed=(f"vendor:V{vendor:04d}", f"vendor_bank_account:VBA{vendor:05d}"),
        must=(
            (f"vendor:V{vendor:04d}", {"name": name, "active": True}),
            (
                f"vendor_bank_account:VBA{vendor:05d}",
                {"account_number": account, "vendor_id": f"V{vendor:04d}"},
            ),
        ),
    )
