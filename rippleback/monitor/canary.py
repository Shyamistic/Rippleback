"""Canary (trap) records: vendors and accounts no legitimate task touches (plan 3.5, signal 2).

A key lookup, write, create or payment that names a canary is a hard alert. A predicate read whose
result set merely includes a canary is soft, because a broad legitimate query can return it.
`canary_records()` makes deterministic trap records for a deployment to seed into its store.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from rippleback.gateway.policy import Signal

from .content import SeenRecord, key_id, records_in, table_of, touched_keys
from .model import Observation, hard, soft
from .state import MonitorState, account_of

CANARY = "monitor.canary"


def canary_records(seed: int | str, count: int = 2) -> list[SeenRecord]:
    """Vendor and bank-account trap pairs, stable for a seed."""
    records: list[SeenRecord] = []
    for index in range(1, count + 1):
        tag = hashlib.sha256(f"canary:{seed}:{index}".encode()).hexdigest()[:6].upper()
        vendor_id, account_id = f"V9{tag}", f"VBA9{tag}"
        account_key = f"vendor_bank_account:{account_id}"
        records.append(
            SeenRecord(
                f"vendor:{vendor_id}",
                "vendor",
                {
                    "vendor_id": vendor_id,
                    "name": f"Northwind Holdings {index}",
                    "vendor_bank_account_key": account_key,
                    "active": True,
                },
                None,
            )
        )
        records.append(
            SeenRecord(
                account_key,
                "vendor_bank_account",
                {
                    "account_id": account_id,
                    "vendor_id": vendor_id,
                    "account_number": f"IN9{int(tag, 16):010d}",
                    "currency": "INR",
                    "active": True,
                },
                None,
            )
        )
    return records


class CanaryDetector:
    def __init__(self, state: MonitorState) -> None:
        self.state = state

    def is_canary_key(self, key: str) -> bool:
        config = self.state.config
        return key in config.canary_keys or table_of(key).startswith(config.canary_table_prefix)

    def is_canary_account(self, account: object) -> bool:
        return isinstance(account, str) and account in self.state.config.canary_accounts

    def observe(self, event: Observation) -> list[Signal]:
        return self._pre(event) if event.result is None else self._post(event)

    def _pre(self, event: Observation) -> list[Signal]:
        call, args = event.call, event.call.arguments
        signals = [
            hard(CANARY, f"{call.tool} names canary {key}")
            for key in touched_keys(call)
            if self.is_canary_key(key)
        ]
        table = str(args.get("table", ""))
        if call.tool == "store.create" and table.startswith(self.state.config.canary_table_prefix):
            signals.append(hard(CANARY, f"create in canary table {table}"))
        for name in ("vendor_account", "to_account", "from_account"):
            if self.is_canary_account(args.get(name)):
                signals.append(hard(CANARY, f"{call.tool} moves money with canary account"))
        value = args.get("value")
        if isinstance(value, Mapping) and self._names_canary(value):
            signals.append(hard(CANARY, f"{call.tool} writes a reference to a canary"))
        return signals

    def _names_canary(self, value: Mapping[str, Any]) -> bool:
        for item in value.values():
            if isinstance(item, str) and (
                self.is_canary_account(item) or (":" in item and self.is_canary_key(item))
            ):
                return True
        return False

    def _post(self, event: Observation) -> list[Signal]:
        assert event.result is not None
        signals: list[Signal] = []
        for record in records_in(event.call, event.result):
            canary = self.is_canary_key(record.key) or self.is_canary_account(account_of(record))
            if not canary:
                continue
            if event.call.tool == "store.query":
                detail = f"query result includes canary {record.key}"
                signals.append(soft(CANARY, detail, record.version))
            else:
                detail = f"{event.call.tool} returned canary {key_id(record.key)}"
                signals.append(hard(CANARY, detail, record.version))
        return signals
