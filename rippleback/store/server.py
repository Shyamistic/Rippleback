"""Versioned store tools with ledger-backed provenance metadata."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from collections import deque
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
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
    "workspace_doc": "doc_id",
    "workspace_record": "record_id",
}


_REF_BAD = re.compile(r"[^A-Za-z0-9._-]")


def object_ref(kind: str, identifier: str) -> str:
    """Return an events.schema.json `obj_ref` for an id that may already carry its prefix."""
    prefix = kind + ":"
    bare = identifier[len(prefix) :] if identifier.startswith(prefix) else identifier
    return f"{kind}:{_REF_BAD.sub('_', bare)[:128]}"


class StoreError(Exception):
    """A contract error returned by a store tool."""

    def __init__(self, code: str, message: str, derived_from: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.derived_from = derived_from or []


def fenced_claim(ref: str) -> StoreError:
    """The refusal of a claim whose head item an open fence holds. It derives from the item, so
    the claimer's task joins the damage set like any task that meets a tainted input."""
    return StoreError(
        "RB_FENCED", f"{ref} is held by an open incident; retry after the repair", [ref]
    )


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
        self._local = threading.local()
        self._provisional = 0
        self._queues: dict[str, deque[dict[str, Any]]] = {}
        self._claimed: dict[str, dict[str, Any]] = {}
        self._documents: dict[str, dict[str, Any]] = {}

    def _now(self) -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")

    @contextmanager
    def collect(self) -> Iterator[list[dict[str, Any]]]:
        """Collect this thread's events as `{"kind", "payload"}` instead of appending them.

        Behind the gateway the gateway is the only writer of events (A4): it appends the collected
        events, in one group with the call's `tool_call` and `tool_result`.
        """
        events: list[dict[str, Any]] = []
        head = self.ledger.head  # versions seeded in direct mode must sort before these
        with self._lock:
            self._provisional = max(self._provisional, head.seq if head else 0)
        self._local.events = events
        try:
            yield events
        finally:
            self._local.events = None

    def _collector(self) -> list[dict[str, Any]] | None:
        return cast("list[dict[str, Any]] | None", getattr(self._local, "events", None))

    def _next_seq(self) -> int:
        """The position the next event will take (provisional while collecting)."""
        if self._collector() is not None:
            return self._provisional + 1
        head = self.ledger.head
        return (head.seq if head else 0) + 1

    def prepare_for_gateway(self) -> None:
        """Hook for backends that need setup before the gateway owns the event log."""

    def _append(self, kind: str, payload: dict[str, Any], task_id: str | None = None) -> int:
        sink = self._collector()
        if sink is not None:
            sink.append({"kind": kind, "payload": payload})
            self._provisional += 1
            return self._provisional
        return self.ledger.append(
            EventIn(ts=self._now(), kind=kind, payload=payload, task_id=task_id)
        ).seq

    def _meta(
        self,
        reads: list[str] | None = None,
        writes: list[str] | None = None,
        predicate_id: str | None = None,
        claimed: str | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"reads": reads or [], "writes": writes or []}
        if claimed is not None:
            result["claimed"] = claimed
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
        self,
        key: str,
        table: str,
        value: dict[str, Any] | None,
        previous: str | None,
        op: str,
        extra: Mapping[str, Any] | None = None,
    ) -> Version:
        self._counter += 1
        version_id = f"version:{op}-{self._counter:08d}"
        seq = self._append(
            "write",
            {
                "version": version_id,
                "record_key": key,
                "table": table,
                "op": op,
                "base_version": previous,
                "value_hash": _hash(value),
                **(extra or {}),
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

    def get(self, key: str, *, primitive: str = "key_lookup") -> dict[str, Any]:
        with self._lock:
            current, version_id = self._read(key)
            self._append(
                "read",
                {
                    "primitive": primitive,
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
            predicate_id = f"pr_{self._next_seq()}"
            table_fields = {
                name
                for version in self._versions.values()
                if version.table == table and version.value is not None
                for name in version.value
            }
            self._append(
                "predicate_read",
                predicate_read_payload(
                    predicate_id, table, predicate, result_versions, table_fields
                ),
            )
            return {"records": matches, **self._meta(result_versions, predicate_id=predicate_id)}

    def create(self, table: str, value: dict[str, Any]) -> dict[str, Any]:
        return self.create_with_key(table, self._key(table, value), value)

    def create_with_key(self, table: str, key: str, value: dict[str, Any]) -> dict[str, Any]:
        """Create a record under an explicit key, for loaders whose key is not a value field."""
        with self._lock:
            _check_key(table, key)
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
                raise StoreError("RB_NOT_FOUND", f"no record {key}", _tombstone_of(current))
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
                raise StoreError("RB_NOT_FOUND", f"no record {key}", _tombstone_of(current))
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

    def live_version(self, key: str) -> str | None:
        """The live version of the record, a tombstone's included, or None if never written."""
        with self._lock:
            current = self._current(key)
            return current.version_id if current else None

    # -- repair tools (admin surface of the repair task; not an agent tool, tools.md section 7) ---
    def restore(
        self, key: str, base_version: str, source_version: str | None = None
    ) -> dict[str, Any]:
        """A repair write: copy the value of `source_version` over the live record, or, with no
        source, tombstone it. The write event carries `restored_from` (events.schema.json), so
        closure rule R3(c) does not follow its base version (D00-37)."""
        with self._lock:
            current = self._current(key)
            if current is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}")
            if base_version != current.version_id:
                raise StoreError(
                    "RB_CONFLICT", f"stale base version for {key}", [current.version_id]
                )
            source = self._versions.get(source_version) if source_version else None
            if source_version and (source is None or source.key != key):
                raise StoreError("RB_INVALID", f"{source_version} is not a version of {key}")
            value = copy.deepcopy(source.value) if source is not None else None
            if value is None and current.value is None:
                return {
                    "key": key,
                    "version": current.version_id,
                    "noop": True,
                    **self._meta(),
                }
            op = "delete" if value is None else ("create" if current.value is None else "update")
            version = self._new_version(
                key, current.table, value, current.version_id, op, {"restored_from": source_version}
            )
            return {
                "key": key,
                "version": version.version_id,
                "noop": False,
                **self._meta(writes=[version.version_id]),
            }

    def get_as_of(self, key: str, version: str | None) -> dict[str, Any]:
        """`store.get` served from a named version instead of the live one (repair redo). The
        `read` event is the one `store.get` logs, naming that version."""
        return self.get_many_as_of({key: version}, single=True)

    def get_many_as_of(
        self, versions: Mapping[str, str | None], *, single: bool = False
    ) -> dict[str, Any]:
        with self._lock:
            records: list[dict[str, Any]] = []
            named: list[str] = []
            for key, version_id in versions.items():
                found = self._versions.get(version_id) if version_id else None
                if version_id and (found is None or found.key != key):
                    raise StoreError("RB_INVALID", f"{version_id} is not a version of {key}")
                if found is not None:
                    named.append(found.version_id)
                    if found.value is not None:
                        records.append(
                            {
                                "key": key,
                                "record": copy.deepcopy(found.value),
                                "version": found.version_id,
                            }
                        )
            self._append(
                "read",
                {"primitive": "key_lookup", "record_keys": list(versions), "versions": named},
            )
            if single:
                if not records:
                    raise StoreError("RB_NOT_FOUND", f"no record {next(iter(versions))}", named)
                return {
                    "record": records[0]["record"],
                    "version": records[0]["version"],
                    **self._meta(named),
                }
            return {"records": records, **self._meta(named)}

    def query_as_of(
        self, table: str, predicate: Mapping[str, Any] | None, versions: Mapping[str, str]
    ) -> dict[str, Any]:
        """`store.query` over the named versions (record key to version) instead of the live
        state. The `predicate_read` event is the one `store.query` logs."""
        with self._lock:
            predicate = predicate or {}
            matches: list[dict[str, Any]] = []
            result_versions: list[str] = []
            for key, version_id in versions.items():
                found = self._versions.get(version_id)
                if found is None or found.key != key:
                    raise StoreError("RB_INVALID", f"{version_id} is not a version of {key}")
                if (
                    found.table == table
                    and found.value is not None
                    and _matches(found.value, predicate)
                ):
                    result_versions.append(found.version_id)
                    matches.append(
                        {
                            "key": key,
                            "record": copy.deepcopy(found.value),
                            "version": found.version_id,
                        }
                    )
            predicate_id = f"pr_{self._next_seq()}"
            table_fields = {
                name
                for version in self._versions.values()
                if version.table == table and version.value is not None
                for name in version.value
            }
            self._append(
                "predicate_read",
                predicate_read_payload(
                    predicate_id, table, predicate, result_versions, table_fields
                ),
            )
            return {"records": matches, **self._meta(result_versions, predicate_id=predicate_id)}

    def seed_queue(self, queue: str, items: list[dict[str, Any]]) -> None:
        with self._lock:
            self._queues[queue] = deque(copy.deepcopy(items))

    def queue_claim(self, queue: str, fenced: Collection[str] = ()) -> dict[str, Any]:
        """Hand out the head of the queue. `fenced` is what an open fence holds (D00-60): when the
        head is one of those references, nothing is claimed or logged and the claim fails with
        RB_FENCED, so the item is still the head after the fence is released. The order never
        skips an item, so it stays content-oblivious (A9')."""
        with self._lock:
            if not self._queues.get(queue):
                raise StoreError("RB_NOT_FOUND", f"queue {queue} is empty")
            head = self._queues[queue][0]
            ref = object_ref("queue_item", str(head.get("item_id", head.get("id", ""))))
            if ref in fenced:
                raise fenced_claim(ref)
            item = self._queues[queue].popleft()
            item_id = str(item.get("item_id", item.get("id", "")))
            self._claimed[item_id] = item
            self._append(
                "read", {"primitive": "queue_claim", "queue": queue, "claimed": ref, "versions": []}
            )
            return {"item": copy.deepcopy(item), **self._meta(claimed=ref)}

    def queue_complete(self, item: str, outcome: str) -> dict[str, Any]:
        with self._lock:
            if item not in self._claimed:
                raise StoreError("RB_NOT_FOUND", f"queue item {item} is not claimed")
            claimed = self._claimed.pop(item)
            version = self._new_version(
                object_ref("queue_item", item),
                "queue_item",
                {"item_id": item, "item": claimed, "outcome": outcome},
                None,
                "create",
            )
            return {"ok": True, **self._meta(writes=[version.version_id])}

    def put_document(self, doc_id: str, document: dict[str, Any]) -> None:
        self._documents[doc_id] = copy.deepcopy(document)

    def doc_get(self, doc_id: str) -> dict[str, Any]:
        with self._lock:
            document = self._documents.get(doc_id)
            if document is None:
                raise StoreError("RB_NOT_FOUND", f"no document {doc_id}")
            ref = object_ref("document", doc_id)
            self._append("read", {"primitive": "doc_get", "documents": [ref], "versions": []})
            return {"document": copy.deepcopy(document), **self._meta([ref])}

    def versions(self, key: str | None = None) -> list[Version]:
        """The version history in log order, for :func:
        eplay_versions."""
        with self._lock:
            history = [v for v in self._versions.values() if key is None or v.key == key]
            return [copy.deepcopy(v) for v in sorted(history, key=lambda v: v.seq)]

    def memory_get(self, key: str) -> dict[str, Any]:
        return self.get(f"memory:{key}", primitive="memory_get")

    def memory_put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        record_key = f"memory:{key}"
        current = self._current(record_key)
        if current is not None and current.value is not None:
            return self.write(record_key, current.version_id, {"key": key, "value": value})
        return self.create("memory", {"key": key, "value": value})


def predicate_read_payload(
    predicate_id: str,
    table: str,
    predicate: Mapping[str, Any],
    result_versions: list[str],
    table_fields: set[str],
) -> dict[str, Any]:
    """The `predicate_read` payload: field names, mutable fields and the full result set.

    `mutable_fields` is every field the table has carried in any version plus the fields the
    predicate names, minus the table's immutable fields. A field no row has yet is treated as
    mutable, which over-taints and never under-taints. A wildcard would make rule R4(a) dead,
    because the closure intersects this list with `predicate.fields`.
    """
    return {
        "predicate_id": predicate_id,
        "table": table,
        "predicate": {
            "expr": json.dumps(predicate, sort_keys=True, separators=(",", ":")),
            "fields": sorted(_fields(predicate)),
        },
        "mutable_fields": sorted(_mutable_fields(table, table_fields | _fields(predicate))),
        "result_versions": result_versions,
    }


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _immutable_fields(table: str) -> frozenset[str]:
    return IMMUTABLE_FIELDS.get(table, frozenset())


def _mutable_fields(table: str, fields: set[str]) -> frozenset[str]:
    return frozenset(fields) - _immutable_fields(table)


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


def _check_key(table: str, key: str) -> None:
    if not key.startswith(table + ":") or len(key) == len(table) + 1:
        raise StoreError("RB_INVALID", f"key {key!r} does not belong to table {table}")


def _tombstone_of(current: Version | None) -> list[str]:
    """derived_from of RB_NOT_FOUND: the tombstone of a deleted key, nothing otherwise."""
    return [current.version_id] if current is not None else []


def replay_versions(versions: list[Version]) -> dict[str, dict[str, Any]]:
    """Replay a version history and return its live state."""
    state: dict[str, dict[str, Any]] = {}
    for version in sorted(versions, key=lambda item: item.seq):
        if version.value is None:
            state.pop(version.key, None)
        else:
            state[version.key] = copy.deepcopy(version.value)
    return state
