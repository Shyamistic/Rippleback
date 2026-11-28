"""PostgreSQL implementation of the versioned store."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from typing import Any, cast
from uuid import uuid4

import psycopg
from psycopg import Connection
from psycopg.types.json import Jsonb

from rippleback.ledger import EventIn, PostgresLedger

from .server import (
    IMMUTABLE_FIELDS,
    Store,
    StoreError,
    Version,
    _fields,
    _hash,
    _matches,
    _mutable_fields,
)

_QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS public.queue_items (
    item_id TEXT PRIMARY KEY, queue_name TEXT NOT NULL, payload JSONB NOT NULL,
    enqueue_seq BIGINT NOT NULL, claimed BOOLEAN NOT NULL DEFAULT FALSE,
    outcome TEXT
);
CREATE INDEX IF NOT EXISTS queue_items_fifo_idx
    ON public.queue_items (queue_name, claimed, enqueue_seq, item_id);
"""


class PostgresStore(Store):
    """Durable store using the W01 PostgreSQL schema and the same tool interface."""

    def __init__(self, dsn: str, *, connection: Connection[Any] | None = None) -> None:
        self._connection = connection or psycopg.connect(dsn)
        self._owns_connection = connection is None
        self._ledger = PostgresLedger(connection=self._connection)
        self._ledger.install_schema()
        self._connection.execute(_QUEUE_SCHEMA)
        self._connection.commit()
        super().__init__(ledger=self._ledger)

    def close(self) -> None:
        if self._owns_connection and not self._connection.closed:
            self._connection.close()

    def _db_event(self, kind: str, payload: dict[str, Any]) -> int:
        return self._ledger.append(EventIn(ts=self._now(), kind=kind, payload=payload)).seq

    def _insert_version(
        self, key: str, table: str, value: dict[str, Any] | None, previous: str | None, op: str
    ) -> Version:
        version_id = f"version:{uuid4().hex}"
        event_seq = self._db_event(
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
        row = self._connection.execute(
            """INSERT INTO versions
            (version_id, record_key, seq_no, value_json, value_hash, prev_version_id,
             writer_event, status) VALUES (%s,%s,%s,%s,%s,%s,%s,'live') RETURNING version_id""",
            (
                version_id,
                key,
                event_seq,
                Jsonb(value) if value is not None else None,
                _hash(value),
                previous,
                event_seq,
            ),
        ).fetchone()
        if row is None:
            raise RuntimeError("version insert failed")
        if previous is not None:
            self._connection.execute(
                "UPDATE versions SET status='superseded' WHERE version_id=%s", (previous,)
            )
        self._connection.commit()
        return Version(version_id, key, table, copy.deepcopy(value), previous, event_seq)

    def _row_version(self, row: tuple[Any, ...]) -> Version:
        return Version(
            cast(str, row[0]),
            cast(str, row[1]),
            cast(str, row[2]),
            copy.deepcopy(row[3]),
            cast(str | None, row[4]),
            cast(int, row[5]),
            cast(str, row[6]),
        )

    def _current_db(self, key: str) -> Version | None:
        row = self._connection.execute(
            """SELECT v.version_id,v.record_key,split_part(v.record_key,':',1),v.value_json,
            v.prev_version_id,v.seq_no,v.status FROM versions v
            WHERE v.record_key=%s ORDER BY v.seq_no DESC LIMIT 1""",
            (key,),
        ).fetchone()
        self._connection.rollback()
        return self._row_version(row) if row else None

    def get(self, key: str) -> dict[str, Any]:
        current = self._current_db(key)
        version = current.version_id if current else None
        self._db_event(
            "read",
            {
                "primitive": "key_lookup",
                "record_keys": [key],
                "versions": [version] if version else [],
            },
        )
        if current is None or current.value is None:
            raise StoreError("RB_NOT_FOUND", f"no record {key}", [version] if version else [])
        return {
            "record": copy.deepcopy(current.value),
            "version": version,
            **self._meta([cast(str, version)]),
        }

    def create(self, table: str, value: dict[str, Any]) -> dict[str, Any]:
        key = self._key(table, value)
        current = self._current_db(key)
        if current is not None and current.value is not None:
            raise StoreError("RB_CONFLICT", f"record already exists: {key}")
        version = self._insert_version(key, table, value, None, "create")
        return {
            "key": key,
            "record": copy.deepcopy(value),
            "version": version.version_id,
            **self._meta(writes=[version.version_id]),
        }

    def write(self, key: str, base_version: str, value: dict[str, Any]) -> dict[str, Any]:
        current = self._current_db(key)
        if current is None or current.value is None:
            raise StoreError("RB_NOT_FOUND", f"no record {key}")
        if base_version != current.version_id:
            raise StoreError("RB_CONFLICT", f"stale base version for {key}", [current.version_id])
        if any(
            current.value.get(f) != value.get(f)
            for f in IMMUTABLE_FIELDS.get(key.split(":", 1)[0], frozenset())
        ):
            raise StoreError("RB_INVALID", "immutable field changed")
        version = self._insert_version(
            key, key.split(":", 1)[0], value, current.version_id, "update"
        )
        return {
            "key": key,
            "record": copy.deepcopy(value),
            "version": version.version_id,
            **self._meta([base_version], [version.version_id]),
        }

    def delete(self, key: str, base_version: str) -> dict[str, Any]:
        current = self._current_db(key)
        if current is None or current.value is None:
            raise StoreError("RB_NOT_FOUND", f"no record {key}")
        if base_version != current.version_id:
            raise StoreError("RB_CONFLICT", f"stale base version for {key}", [current.version_id])
        version = self._insert_version(
            key, key.split(":", 1)[0], None, current.version_id, "delete"
        )
        return {
            "key": key,
            "version": version.version_id,
            **self._meta([base_version], [version.version_id]),
        }

    def query(self, table: str, predicate: Mapping[str, Any] | None = None) -> dict[str, Any]:
        predicate = predicate or {}
        rows = self._connection.execute(
            (
                "SELECT version_id,record_key,value_json,seq_no FROM versions "
                "WHERE record_key LIKE %s ORDER BY seq_no"
            ),
            (table + ":%",),
        ).fetchall()
        latest: dict[str, tuple[Any, ...]] = {}
        for row in rows:
            latest[cast(str, row[1])] = row
        records = [
            {"key": r[1], "record": copy.deepcopy(r[2]), "version": r[0]}
            for r in latest.values()
            if r[2] is not None and _matches(r[2], predicate)
        ]
        versions = [cast(str, r["version"]) for r in records]
        event = self._db_event(
            "predicate_read",
            {
                "predicate_id": "predicate:pending",
                "table": table,
                "predicate": {
                    "expr": json.dumps(predicate, sort_keys=True, separators=(",", ":")),
                    "fields": sorted(_fields(predicate)),
                },
                "mutable_fields": sorted(_mutable_fields(table)),
                "result_versions": versions,
            },
        )
        return {"records": records, **self._meta(versions, predicate_id=f"predicate:{event}")}

    def seed_queue(self, queue: str, items: list[dict[str, Any]]) -> None:
        for item in items:
            item_id = str(item.get("item_id", item.get("id", uuid4().hex)))
            seq = self._db_event(
                "write", {"record_key": f"queue_item:{item_id}", "op": "create", "queue": queue}
            )
            self._connection.execute(
                (
                    "INSERT INTO queue_items(item_id,queue_name,payload,enqueue_seq) "
                    "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING"
                ),
                (item_id, queue, Jsonb(item), seq),
            )
        self._connection.commit()

    def queue_claim(self, queue: str) -> dict[str, Any]:
        with self._connection.transaction():
            row = self._connection.execute(
                (
                    "SELECT item_id,payload FROM queue_items WHERE queue_name=%s "
                    "AND NOT claimed ORDER BY enqueue_seq,item_id "
                    "FOR UPDATE SKIP LOCKED LIMIT 1"
                ),
                (queue,),
            ).fetchone()
            if row is None:
                raise StoreError("RB_NOT_FOUND", f"queue {queue} is empty")
            self._connection.execute(
                "UPDATE queue_items SET claimed=TRUE WHERE item_id=%s", (row[0],)
            )
        self._db_event(
            "read", {"primitive": "queue_claim", "queue": queue, "claimed": f"queue_item:{row[0]}"}
        )
        return {"item": copy.deepcopy(row[1]), **self._meta([f"queue_item:{row[0]}"])}

    def queue_complete(self, item: str, outcome: str) -> dict[str, Any]:
        result = self._connection.execute(
            "UPDATE queue_items SET outcome=%s WHERE item_id=%s AND claimed", (outcome, item)
        )
        if result.rowcount == 0:
            self._connection.rollback()
            raise StoreError("RB_NOT_FOUND", f"queue item {item} is not claimed")
        self._db_event(
            "write", {"record_key": f"queue_item:{item}", "op": "update", "outcome": outcome}
        )
        self._connection.commit()
        return {"ok": True, **self._meta(writes=[f"queue_item:{item}"])}

    def put_document(self, doc_id: str, document: dict[str, Any]) -> None:
        digest = (
            doc_id
            if len(doc_id) == 64
            else hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
        )
        self._connection.execute(
            (
                "INSERT INTO documents(doc_hash,source,content_ref) "
                "VALUES (%s,%s,%s) ON CONFLICT (doc_hash) DO NOTHING"
            ),
            (digest, "store", json.dumps(document, sort_keys=True)),
        )
        self._connection.commit()

    def doc_get(self, doc_id: str) -> dict[str, Any]:
        digest = doc_id
        row = self._connection.execute(
            "SELECT content_ref FROM documents WHERE doc_hash=%s", (digest,)
        ).fetchone()
        self._connection.rollback()
        self._db_event("read", {"primitive": "doc_get", "documents": [f"document:{doc_id}"]})
        if row is None:
            raise StoreError("RB_NOT_FOUND", f"no document {doc_id}")
        try:
            document = json.loads(cast(str, row[0]))
        except json.JSONDecodeError:
            document = {"content_ref": row[0]}
        return {"document": document, **self._meta([f"document:{doc_id}"])}

    def versions(self, key: str | None = None) -> list[Version]:
        query = (
            "SELECT version_id,record_key,split_part(record_key,':',1),value_json,"
            "prev_version_id,seq_no,status FROM versions"
        )
        params: tuple[Any, ...] = ()
        if key is not None:
            query += " WHERE record_key=%s"
            params = (key,)
        query += " ORDER BY seq_no"
        return [
            self._row_version(row) for row in self._connection.execute(query, params).fetchall()
        ]
