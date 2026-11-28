"""Versioned store tools with ledger-backed provenance metadata."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from rippleback.ledger import EventIn, EventRef, InMemoryLedger


class LedgerLike(Protocol):
    @property
    def head(self) -> EventRef | None: ...

    def append(self, event: EventIn) -> EventRef: ...


IMMUTABLE_FIELDS: dict[str, frozenset[str]] = {
    "invoice": frozenset({"invoice_number", "vendor_id"}),
    "vendor": frozenset({"vendor_id"}),
    "purchase_order": frozenset({"po_number"}),
    "goods_receipt": frozenset({"gr_number"}),
}
KEY_FIELDS = {
    "vendor": "vendor_id",
    "vendor_bank_account": "account_id",
    "purchase_order": "po_number",
    "goods_receipt": "gr_number",
    "invoice": "invoice_number",
    "approval": "approval_id",
    "payment": "payment_id",
    "ledger_entry": "entry_id",
    "report": "report_id",
    "memory": "key",
}


class StoreError(Exception):
    """A contract error returned by a store tool."""

    def __init__(self, code: str, message: str, derived_from: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.derived_from = derived_from or []


@dataclass
class Version:
    version_id: str
    key: str
    table: str
    value: dict[str, Any] | None
    previous: str | None
    seq: int
    status: str = "live"


class Store:
    """Thread-safe implementation of the store contract.

    The same implementation is useful in simulation mode and can be supplied with a ledger
    implementation by the gateway.  All mutations and provenance events are serialized together.
    """

    def __init__(self, ledger: LedgerLike | None = None) -> None:
        self.ledger: LedgerLike = ledger or InMemoryLedger()
        self._lock = threading.RLock()
        self._versions: dict[str, Version] = {}
        self._history: dict[str, list[str]] = {}
        self._live: dict[str, str] = {}
        self._tables: dict[str, str] = {}
        self._counter = 0
        self._queues: dict[str, deque[dict[str, Any]]] = {}
        self._claimed: dict[str, dict[str, Any]] = {}
        self._documents: dict[str, dict[str, Any]] = {}

    def _now(self) -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")

    def _append(self, kind: str, payload: dict[str, Any], task_id: str | None = None) -> int:
        return self.ledger.append(
            EventIn(ts=self._now(), kind=kind, payload=payload, task_id=task_id)
        ).seq

    def _meta(
        self,
        reads: list[str] | None = None,
        writes: list[str] | None = None,
        predicate_id: str | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"reads": reads or [], "writes": writes or []}
        if predicate_id is not None:
            result["predicate_id"] = predicate_id
        return {"_meta": {"rippleback": result}}

    def _key(self, table: str, value: Mapping[str, Any]) -> str:
        explicit = value.get("_key")
        identifier = explicit if isinstance(explicit, str) else value.get(KEY_FIELDS.get(table, ""))
        if not isinstance(identifier, str) or not identifier:
            raise StoreError("RB_INVALID", f"cannot derive key for table {table}")
        return identifier if identifier.startswith(table + ":") else f"{table}:{identifier}"

    def _current(self, key: str) -> Version | None:
        version_id = self._live.get(key)
        return self._versions.get(version_id) if version_id else None

    def _read(self, key: str) -> tuple[Version | None, str | None]:
        current = self._current(key)
        return current, current.version_id if current else None

    def _new_version(
        self, key: str, table: str, value: dict[str, Any] | None, previous: str | None, op: str
    ) -> Version:
        self._counter += 1
        version_id = f"version:{op}:{self._counter:08d}"
        seq = self._append(
            "write",
            {
                "version": version_id,
                "record_key": key,
                "table": table,
                "op": op,
                "base_version": previous,
                "value_hash": _hash(value),
            },
        )
        if previous and previous in self._versions:
            self._versions[previous].status = "superseded"
        version = Version(version_id, key, table, copy.deepcopy(value), previous, seq)
        self._versions[version_id] = version
        self._history.setdefault(key, []).append(version_id)
        self._tables[key] = table
        self._live[key] = version_id
        return version

    def get(self, key: str) -> dict[str, Any]:
        with self._lock:
            current, version_id = self._read(key)
            self._append(
                "read",
                {
                    "primitive": "key_lookup",
                    "record_keys": [key],
                    "versions": [version_id] if version_id else [],
                },
            )
            if current is None or current.value is None:
                raise StoreError(
                    "RB_NOT_FOUND", f"no record {key}", [version_id] if version_id else []
                )
            return {
                "record": copy.deepcopy(current.value),
                "version": version_id,
                **self._meta([cast(str, version_id)]),
            }

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        with self._lock:
            records: list[dict[str, Any]] = []
            versions: list[str] = []
            for key in keys:
                current, version_id = self._read(key)
                if version_id:
                    versions.append(version_id)
                if current is not None and current.value is not None:
                    records.append(
                        {"key": key, "record": copy.deepcopy(current.value), "version": version_id}
                    )
            self._append(
                "read", {"primitive": "key_lookup", "record_keys": keys, "versions": versions}
            )
            return {"records": records, **self._meta(versions)}

    def query(self, table: str, predicate: Mapping[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            predicate = predicate or {}
            matches = []
            result_versions: list[str] = []
            for key, version_id in self._live.items():
                current = self._versions[version_id]
                if (
                    current.table == table
                    and current.value is not None
                    and _matches(current.value, predicate)
                ):
                    result_versions.append(version_id)
                    matches.append(
                        {"key": key, "record": copy.deepcopy(current.value), "version": version_id}
                    )
            fields = sorted(_fields(predicate))
            expr = json.dumps(predicate, sort_keys=True, separators=(",", ":"))
            event = self._append(
                "predicate_read",
                {
                    "predicate_id": "predicate:pending",
                    "table": table,
                    "predicate": {"expr": expr, "fields": fields},
                    "mutable_fields": sorted(_mutable_fields(table)),
                    "result_versions": result_versions,
                },
            )
            predicate_id = f"predicate:{event}"
            return {"records": matches, **self._meta(result_versions, predicate_id=predicate_id)}

    def create(self, table: str, value: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            key = self._key(table, value)
            existing = self._current(key)
            if existing is not None and existing.value is not None:
                raise StoreError("RB_CONFLICT", f"record already exists: {key}")
            version = self._new_version(key, table, value, None, "create")
            return {
                "key": key,
                "record": copy.deepcopy(value),
                "version": version.version_id,
                **self._meta(writes=[version.version_id]),
            }

    def write(self, key: str, base_version: str, value: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            current = self._current(key)
            if current is None or current.value is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}")
            if base_version != current.version_id:
                raise StoreError(
                    "RB_CONFLICT", f"stale base version for {key}", [current.version_id]
                )
            if any(
                current.value.get(field) != value.get(field)
                for field in _immutable_fields(self._tables[key])
            ):
                raise StoreError("RB_INVALID", "immutable field changed")
            version = self._new_version(key, current.table, value, current.version_id, "update")
            return {
                "key": key,
                "record": copy.deepcopy(value),
                "version": version.version_id,
                **self._meta([base_version], [version.version_id]),
            }

    def delete(self, key: str, base_version: str) -> dict[str, Any]:
        with self._lock:
            current = self._current(key)
            if current is None or current.value is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}")
            if base_version != current.version_id:
                raise StoreError(
                    "RB_CONFLICT", f"stale base version for {key}", [current.version_id]
                )
            version = self._new_version(key, current.table, None, current.version_id, "delete")
            return {
                "key": key,
                "version": version.version_id,
                **self._meta([base_version], [version.version_id]),
            }

    def seed_queue(self, queue: str, items: list[dict[str, Any]]) -> None:
        with self._lock:
            self._queues[queue] = deque(copy.deepcopy(items))

    def queue_claim(self, queue: str) -> dict[str, Any]:
        with self._lock:
            if not self._queues.get(queue):
                self._append("read", {"primitive": "queue_claim", "queue": queue})
                raise StoreError("RB_NOT_FOUND", f"queue {queue} is empty")
            item = self._queues[queue].popleft()
            item_id = str(item.get("item_id", item.get("id", "")))
            self._claimed[item_id] = item
            ref = f"queue_item:{item_id}"
            self._append("read", {"primitive": "queue_claim", "queue": queue, "claimed": ref})
            return {"item": copy.deepcopy(item), **self._meta([ref])}

    def queue_complete(self, item: str, outcome: str) -> dict[str, Any]:
        with self._lock:
            if item not in self._claimed:
                raise StoreError("RB_NOT_FOUND", f"queue item {item} is not claimed")
            self._claimed.pop(item)
            self._append(
                "write", {"record_key": f"queue_item:{item}", "op": "update", "outcome": outcome}
            )
            return {"ok": True, **self._meta(writes=[f"queue_item:{item}"])}

    def put_document(self, doc_id: str, document: dict[str, Any]) -> None:
        self._documents[doc_id] = copy.deepcopy(document)

    def doc_get(self, doc_id: str) -> dict[str, Any]:
        with self._lock:
            document = self._documents.get(doc_id)
            self._append("read", {"primitive": "doc_get", "documents": [f"document:{doc_id}"]})
            if document is None:
                raise StoreError("RB_NOT_FOUND", f"no document {doc_id}")
            return {"document": copy.deepcopy(document), **self._meta([f"document:{doc_id}"])}

    def memory_get(self, key: str) -> dict[str, Any]:
        return self.get(f"memory:{key}")

    def memory_put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        record_key = f"memory:{key}"
        current = self._current(record_key)
        if current is not None and current.value is not None:
            return self.write(record_key, current.version_id, {"key": key, "value": value})
        return self.create("memory", {"key": key, "value": value})


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _immutable_fields(table: str) -> frozenset[str]:
    return IMMUTABLE_FIELDS.get(table, frozenset())


def _mutable_fields(table: str) -> frozenset[str]:
    return frozenset({"*"}) - _immutable_fields(table)


def _fields(predicate: object) -> set[str]:
    if not isinstance(predicate, Mapping):
        return set()
    result: set[str] = set()
    field = predicate.get("field")
    if isinstance(field, str):
        result.add(field)
    for clause in predicate.get("clauses", []):
        result.update(_fields(clause))
    return result


def _matches(value: Mapping[str, Any], predicate: object) -> bool:
    if not isinstance(predicate, Mapping):
        return True
    op = predicate.get("op")
    if op == "and":
        return all(_matches(value, p) for p in predicate.get("clauses", []))
    if op == "or":
        return any(_matches(value, p) for p in predicate.get("clauses", []))
    field = predicate.get("field")
    actual = value.get(field) if isinstance(field, str) else None
    expected = predicate.get("value")
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        values = predicate.get("values", [])
        return bool(actual in values) if isinstance(values, list) else False
    if op in {"gte", "lte", "gt", "lt"}:
        if actual is None or expected is None:
            return False
        try:
            if op == "gte":
                return bool(actual >= expected)
            if op == "lte":
                return bool(actual <= expected)
            if op == "gt":
                return bool(actual > expected)
            return bool(actual < expected)
        except TypeError:
            return False
    return True


def replay_versions(versions: list[Version]) -> dict[str, dict[str, Any]]:
    """Replay a version history and return its live state."""
    state: dict[str, dict[str, Any]] = {}
    for version in sorted(versions, key=lambda item: item.seq):
        if version.value is None:
            state.pop(version.key, None)
        else:
            state[version.key] = copy.deepcopy(version.value)
    return state
