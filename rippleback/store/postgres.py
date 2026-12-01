"""PostgreSQL implementation of the versioned store (W02b, completed in W02c).

Every tool call is one database transaction. The transaction first takes the ledger's advisory
lock (the "commit lock" of tools.md section 10), so the event rows, the version rows and the base
check of a write are decided and committed together, and the hash chain stays contiguous across any
number of connections. Concurrent clients are therefore serialized in commit order, which is the
order of the event log. ``queue.claim`` additionally selects its row ``FOR UPDATE SKIP LOCKED``, so
a writer outside this class cannot make two claimers take the same item.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from queue import Empty, LifoQueue
from typing import Any, TypeVar, cast
from uuid import uuid4

import psycopg
from psycopg import Connection
from psycopg.types.json import Jsonb

from rippleback.ledger import GENESIS_HASH, EventIn, EventRef, PostgresLedger, seal_event
from rippleback.ledger.hashing import canonical_json

from .server import (
    IMMUTABLE_FIELDS,
    Store,
    StoreError,
    Version,
    _check_key,
    _hash,
    _matches,
    _tombstone_of,
    fenced_claim,
    object_ref,
    predicate_read_payload,
)

# The key public.append_event uses, so store transactions and ledger appends exclude each other.
LEDGER_LOCK = 834736218
_SCHEMA_LOCK = 834736219
# Serializes store transactions when the gateway, not the store, appends the events.
_STORE_LOCK = 834736220

_STORE_SCHEMA = """
CREATE SEQUENCE IF NOT EXISTS public.queue_enqueue_seq;
CREATE TABLE IF NOT EXISTS public.queue_items (
    item_id TEXT PRIMARY KEY,
    queue_name TEXT NOT NULL,
    payload JSONB NOT NULL,
    enqueue_seq BIGINT NOT NULL,
    claimed BOOLEAN NOT NULL DEFAULT FALSE,
    claimed_seq BIGINT,
    outcome TEXT
);
CREATE INDEX IF NOT EXISTS queue_items_fifo_idx
    ON public.queue_items (queue_name, claimed, enqueue_seq, item_id);
CREATE TABLE IF NOT EXISTS public.store_documents (
    doc_id TEXT PRIMARY KEY,
    doc_hash TEXT NOT NULL REFERENCES public.documents (doc_hash)
);
CREATE SEQUENCE IF NOT EXISTS public.store_event_seq;
CREATE UNIQUE INDEX IF NOT EXISTS versions_prev_unique_idx
    ON public.versions (prev_version_id) WHERE prev_version_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS versions_table_idx
    ON public.versions ((split_part(record_key, ':', 1)), record_key, seq_no);
"""

_VERSION_COLUMNS = (
    "version_id, record_key, split_part(record_key, ':', 1), value_json, prev_version_id, "
    "seq_no, status"
)

T = TypeVar("T")


class _Txn:
    """One open transaction holding the ledger lock once it has appended or read the head."""

    def __init__(self, store: PostgresStore, connection: Connection[Any]) -> None:
        self._store = store
        self.connection = connection
        self._head: tuple[int, str] | None = None
        self._pending: int | None = None

    @property
    def collecting(self) -> bool:
        return self._store._collector() is not None

    def lock(self) -> None:
        if self._head is not None:
            return
        if self.collecting:
            self.connection.execute("SELECT pg_advisory_xact_lock(%s)", (_STORE_LOCK,))
            self._head = (0, GENESIS_HASH)
            return
        self.connection.execute("SELECT pg_advisory_xact_lock(%s)", (LEDGER_LOCK,))
        row = self.connection.execute("SELECT seq, hash FROM public.ledger_head()").fetchone()
        self._head = (cast(int, row[0]), cast(str, row[1])) if row else (0, GENESIS_HASH)

    @property
    def next_seq(self) -> int:
        self.lock()
        if self.collecting:
            if self._pending is None:
                self._pending = self._allocate()
            return self._pending
        assert self._head is not None
        return self._head[0] + 1

    def _allocate(self) -> int:
        """The next provisional position: above every stored version and never given twice.

        The sequence alone can sit below versions that direct mode (seeding) wrote with ledger
        positions, and taking GREATEST of the two would then hand the same number to every read
        until the sequence caught up, so two reads would share a predicate id. The sequence is
        therefore moved past the stored versions first; the store lock this runs under keeps the
        two statements from interleaving with another allocation.
        """
        top_row = self.connection.execute(
            "SELECT COALESCE(max(seq_no), 0) FROM public.versions"
        ).fetchone()
        assert top_row is not None
        row = self.connection.execute("SELECT nextval('public.store_event_seq')").fetchone()
        assert row is not None
        if cast(int, row[0]) <= cast(int, top_row[0]):
            row = self.connection.execute(
                "SELECT setval('public.store_event_seq', %s)", (cast(int, top_row[0]) + 1,)
            ).fetchone()
            assert row is not None
        return cast(int, row[0])

    def append(self, kind: str, payload: dict[str, Any]) -> int:
        """Append one sealed event inside this transaction and return its seq.

        While the store serves the gateway the event is handed back to the caller instead, with a
        provisional position; the gateway appends it to the one ledger.
        """
        self.lock()
        sink = self._store._collector()
        if sink is not None:
            seq = self._pending if self._pending is not None else self._allocate()
            self._pending = None
            sink.append({"kind": kind, "payload": payload})
            return seq
        assert self._head is not None
        seq, previous = self._head[0] + 1, self._head[1]
        sealed = seal_event(
            EventIn(ts=self._store._now(), kind=kind, payload=payload), seq, previous
        )
        self.connection.execute(
            """INSERT INTO public.events (seq, ts, agent_id, task_id, kind, epoch, payload,
            payload_hash, payload_ref, prev_hash, hash)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            PostgresLedger._event_values(sealed, seq),
        )
        self._head = (seq, cast(str, sealed["hash"]))
        return seq

    def record_reads(self, event_seq: int, version_ids: list[str]) -> None:
        if self.collecting:
            return
        for version_id in dict.fromkeys(version_ids):
            self.connection.execute(
                "INSERT INTO public.reads (event_seq, version_id) VALUES (%s, %s)",
                (event_seq, version_id),
            )

    def current(self, key: str) -> Version | None:
        row = self.connection.execute(
            f"SELECT {_VERSION_COLUMNS} FROM public.versions WHERE record_key = %s "
            "ORDER BY seq_no DESC LIMIT 1",
            (key,),
        ).fetchone()
        return _row_version(row) if row else None

    def version(self, version_id: str) -> Version | None:
        row = self.connection.execute(
            f"SELECT {_VERSION_COLUMNS} FROM public.versions WHERE version_id = %s",
            (version_id,),
        ).fetchone()
        return _row_version(row) if row else None


def _row_version(row: tuple[Any, ...]) -> Version:
    return Version(
        cast(str, row[0]),
        cast(str, row[1]),
        cast(str, row[2]),
        copy.deepcopy(row[3]),
        cast("str | None", row[4]),
        cast(int, row[5]),
        cast(str, row[6]),
    )


class _LazyLedger:
    """The read view of the ledger, connected on first use.

    The store itself needs only its pool: appends go through its own transactions. A store that
    never reads its ledger view (a claimer, a worker) then holds one connection per pool slot
    and not one more, which matters at Postgres's default of 100 connections when fifty stores
    run at once.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._ledger: PostgresLedger | None = None
        self._lock = threading.Lock()

    def _get(self) -> PostgresLedger:
        with self._lock:
            if self._ledger is None:
                self._ledger = PostgresLedger(self._dsn)
            return self._ledger

    @property
    def head(self) -> EventRef | None:
        return self._get().head

    def append(self, event: EventIn) -> EventRef:
        return self._get().append(event)

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  (events(), verify(), connection)
        return getattr(self._get(), name)

    def close(self) -> None:
        with self._lock:
            if self._ledger is not None:
                self._ledger.close()
                self._ledger = None


class PostgresStore(Store):
    """Durable store on the W01 ledger schema, behind the same tool methods as :class:`Store`.

    ``ledger`` is a read view of the same database. Appends go through the store's own
    transactions; appending through ``ledger`` directly would hold a stale head and fail with a
    key violation, which resets its cache.
    """

    def __init__(self, dsn: str, *, pool_size: int = 8, install_schema: bool = True) -> None:
        self._dsn = dsn
        self._pool: LifoQueue[Connection[Any]] = LifoQueue()
        self._connections: list[Connection[Any]] = []
        self._pool_lock = threading.Lock()
        self._pool_size = pool_size
        self._closed = False
        if install_schema:
            installer = PostgresLedger(dsn)
            try:
                self._install_schema(installer)
            finally:
                installer.close()
        ledger = _LazyLedger(dsn)
        super().__init__(ledger=ledger)
        self._pg_ledger = ledger

    @staticmethod
    def _install_schema(ledger: PostgresLedger) -> None:
        connection = ledger.connection
        connection.execute("SELECT pg_advisory_lock(%s)", (_SCHEMA_LOCK,))
        try:
            ledger.install_schema()
            connection.execute(_STORE_SCHEMA)
        finally:
            connection.execute("SELECT pg_advisory_unlock(%s)", (_SCHEMA_LOCK,))

    def prepare_for_gateway(self) -> None:
        """Let versions be written before their events exist.

        `versions.seq_no` and `writer_event` reference `events`, but behind the gateway the events
        are appended after the call returns. The store then numbers versions from its own sequence
        and the two foreign keys are dropped; ordering still follows `seq_no`.
        """
        with self._transaction() as tx:
            tx.connection.execute(
                "ALTER TABLE public.versions DROP CONSTRAINT IF EXISTS versions_seq_no_fkey, "
                "DROP CONSTRAINT IF EXISTS versions_writer_event_fkey"
            )

    def close(self) -> None:
        self._closed = True
        with self._pool_lock:
            for connection in self._connections:
                if not connection.closed:
                    connection.close()
            self._connections.clear()
        self._pg_ledger.close()

    def __enter__(self) -> PostgresStore:
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    # -- transactions ------------------------------------------------------------------------

    def _acquire(self) -> Connection[Any]:
        try:
            return self._pool.get_nowait()
        except Empty:
            pass
        with self._pool_lock:
            if len(self._connections) < self._pool_size:
                connection = psycopg.connect(self._dsn, autocommit=True)
                self._connections.append(connection)
                return connection
        return self._pool.get()

    @contextmanager
    def _transaction(self) -> Iterator[_Txn]:
        connection = self._acquire()
        try:
            with connection.transaction():
                yield _Txn(self, connection)
        finally:
            self._pool.put(connection)

    def _run(self, work: Callable[[_Txn], T]) -> T:
        """Run ``work`` in one transaction. A StoreError commits what ``work`` recorded first.

        A failed lookup still emits its ``read`` (D00-43), so the event must survive the error.
        """
        failure: StoreError | None = None
        result: T | None = None
        with self._transaction() as tx:
            try:
                result = work(tx)
            except StoreError as error:
                failure = error
        if failure is not None:
            raise failure
        return cast(T, result)

    # -- versions ----------------------------------------------------------------------------

    def _write_version(
        self,
        tx: _Txn,
        key: str,
        table: str,
        value: dict[str, Any] | None,
        previous: str | None,
        op: str,
        extra: Mapping[str, Any] | None = None,
    ) -> Version:
        seq = tx.next_seq
        # Versions numbered here, not by a ledger append, carry an "s" so they never collide with
        # the seq-numbered ones of direct mode (seeding, unit tests).
        version_id = f"version:{op}-{'s' if tx.collecting else ''}{seq:08d}"
        tx.append(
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
        tx.connection.execute(
            """INSERT INTO public.versions (version_id, record_key, seq_no, value_json,
            value_hash, prev_version_id, writer_event, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'live')""",
            (
                version_id,
                key,
                seq,
                Jsonb(value) if value is not None else None,
                _hash(value),
                previous,
                seq,
            ),
        )
        if previous is not None:
            tx.connection.execute(
                "UPDATE public.versions SET status = 'superseded' WHERE version_id = %s",
                (previous,),
            )
        return Version(version_id, key, table, copy.deepcopy(value), previous, seq)

    # -- reads -------------------------------------------------------------------------------

    def get(self, key: str, *, primitive: str = "key_lookup") -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            current = tx.current(key)
            version_id = current.version_id if current else None
            seq = tx.append(
                "read",
                {
                    "primitive": primitive,
                    "record_keys": [key],
                    "versions": [version_id] if version_id else [],
                },
            )
            if version_id:
                tx.record_reads(seq, [version_id])
            if current is None or current.value is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}", _tombstone_of(current))
            return {
                "record": copy.deepcopy(current.value),
                "version": version_id,
                **self._meta([current.version_id]),
            }

        return self._run(work)

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            records: list[dict[str, Any]] = []
            versions: list[str] = []
            for key in keys:
                current = tx.current(key)
                if current is None:
                    continue
                versions.append(current.version_id)
                if current.value is not None:
                    records.append(
                        {
                            "key": key,
                            "record": copy.deepcopy(current.value),
                            "version": current.version_id,
                        }
                    )
            seq = tx.append(
                "read", {"primitive": "key_lookup", "record_keys": keys, "versions": versions}
            )
            tx.record_reads(seq, versions)
            return {"records": records, **self._meta(versions)}

        return self._run(work)

    def query(self, table: str, predicate: Mapping[str, Any] | None = None) -> dict[str, Any]:
        predicate = predicate or {}

        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            rows = tx.connection.execute(
                """SELECT version_id, record_key, value_json FROM (
                     SELECT DISTINCT ON (record_key) version_id, record_key, value_json,
                            min(seq_no) OVER (PARTITION BY record_key) AS first_seq
                     FROM public.versions WHERE split_part(record_key, ':', 1) = %s
                     ORDER BY record_key, seq_no DESC
                   ) latest WHERE value_json IS NOT NULL ORDER BY first_seq""",
                (table,),
            ).fetchall()
            matches = [
                {"key": row[1], "record": copy.deepcopy(row[2]), "version": row[0]}
                for row in rows
                if _matches(row[2], predicate)
            ]
            return self._predicate_read(tx, table, predicate, matches)

        return self._run(work)

    def _predicate_read(
        self, tx: _Txn, table: str, predicate: Mapping[str, Any], matches: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Log the `predicate_read` of a query whose matching rows are `matches`, and answer it."""
        result_versions = [cast(str, match["version"]) for match in matches]
        table_fields = {
            cast(str, row[0])
            for row in tx.connection.execute(
                """SELECT DISTINCT k FROM public.versions v,
                   LATERAL jsonb_object_keys(v.value_json) AS k
                   WHERE split_part(v.record_key, ':', 1) = %s
                     AND jsonb_typeof(v.value_json) = 'object'""",
                (table,),
            ).fetchall()
        }
        predicate_id = f"pr_{tx.next_seq}"
        payload = predicate_read_payload(
            predicate_id, table, predicate, result_versions, table_fields
        )
        seq = tx.append("predicate_read", payload)
        if not tx.collecting:
            tx.connection.execute(
                """INSERT INTO public.predicate_reads
            (event_seq, "table", predicate_json, mutable_fields, result_versions)
            VALUES (%s, %s, %s, %s, %s)""",
                (
                    seq,
                    table,
                    Jsonb(payload["predicate"]),
                    payload["mutable_fields"],
                    result_versions,
                ),
            )
        tx.record_reads(seq, result_versions)
        return {"records": matches, **self._meta(result_versions, predicate_id=predicate_id)}

    def live_version(self, key: str) -> str | None:
        with self._transaction() as tx:
            current = tx.current(key)
        return current.version_id if current else None

    # -- repair tools (the same behaviour as Store; admin surface, tools.md section 7) -------

    def restore(
        self, key: str, base_version: str, source_version: str | None = None
    ) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            current = tx.current(key)
            if current is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}")
            if base_version != current.version_id:
                raise StoreError(
                    "RB_CONFLICT", f"stale base version for {key}", [current.version_id]
                )
            source = tx.version(source_version) if source_version else None
            if source_version and (source is None or source.key != key):
                raise StoreError("RB_INVALID", f"{source_version} is not a version of {key}")
            value = copy.deepcopy(source.value) if source is not None else None
            if value is None and current.value is None:
                return {"key": key, "version": current.version_id, "noop": True, **self._meta()}
            op = "delete" if value is None else ("create" if current.value is None else "update")
            version = self._write_version(
                tx,
                key,
                current.table,
                value,
                current.version_id,
                op,
                {"restored_from": source_version},
            )
            return {
                "key": key,
                "version": version.version_id,
                "noop": False,
                **self._meta(writes=[version.version_id]),
            }

        return self._run(work)

    def get_many_as_of(
        self, versions: Mapping[str, str | None], *, single: bool = False
    ) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            records: list[dict[str, Any]] = []
            named: list[str] = []
            for key, version_id in versions.items():
                found = tx.version(version_id) if version_id else None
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
            seq = tx.append(
                "read",
                {"primitive": "key_lookup", "record_keys": list(versions), "versions": named},
            )
            tx.record_reads(seq, named)
            if single:
                if not records:
                    raise StoreError("RB_NOT_FOUND", f"no record {next(iter(versions))}", named)
                return {
                    "record": records[0]["record"],
                    "version": records[0]["version"],
                    **self._meta(named),
                }
            return {"records": records, **self._meta(named)}

        return self._run(work)

    def query_as_of(
        self, table: str, predicate: Mapping[str, Any] | None, versions: Mapping[str, str]
    ) -> dict[str, Any]:
        predicate = predicate or {}

        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            matches: list[dict[str, Any]] = []
            for key, version_id in versions.items():
                found = tx.version(version_id)
                if found is None or found.key != key:
                    raise StoreError("RB_INVALID", f"{version_id} is not a version of {key}")
                if (
                    found.table == table
                    and found.value is not None
                    and _matches(found.value, predicate)
                ):
                    matches.append(
                        {
                            "key": key,
                            "record": copy.deepcopy(found.value),
                            "version": found.version_id,
                        }
                    )
            return self._predicate_read(tx, table, predicate, matches)

        return self._run(work)

    # -- writes ------------------------------------------------------------------------------

    def create(self, table: str, value: dict[str, Any]) -> dict[str, Any]:
        return self.create_with_key(table, self._key(table, value), value)

    def create_with_key(self, table: str, key: str, value: dict[str, Any]) -> dict[str, Any]:
        _check_key(table, key)

        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            existing = tx.current(key)
            if existing is not None and existing.value is not None:
                raise StoreError("RB_CONFLICT", f"record already exists: {key}")
            version = self._write_version(tx, key, table, value, None, "create")
            return {
                "key": key,
                "record": copy.deepcopy(value),
                "version": version.version_id,
                **self._meta(writes=[version.version_id]),
            }

        return self._run(work)

    def write(self, key: str, base_version: str, value: dict[str, Any]) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            current = tx.current(key)
            if current is None or current.value is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}", _tombstone_of(current))
            if base_version != current.version_id:
                raise StoreError(
                    "RB_CONFLICT", f"stale base version for {key}", [current.version_id]
                )
            if any(
                current.value.get(field) != value.get(field)
                for field in IMMUTABLE_FIELDS.get(current.table, frozenset())
            ):
                raise StoreError("RB_INVALID", "immutable field changed")
            version = self._write_version(
                tx, key, current.table, value, current.version_id, "update"
            )
            return {
                "key": key,
                "record": copy.deepcopy(value),
                "version": version.version_id,
                **self._meta([base_version], [version.version_id]),
            }

        return self._run(work)

    def delete(self, key: str, base_version: str) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            current = tx.current(key)
            if current is None or current.value is None:
                raise StoreError("RB_NOT_FOUND", f"no record {key}", _tombstone_of(current))
            if base_version != current.version_id:
                raise StoreError(
                    "RB_CONFLICT", f"stale base version for {key}", [current.version_id]
                )
            version = self._write_version(
                tx, key, current.table, None, current.version_id, "delete"
            )
            return {
                "key": key,
                "version": version.version_id,
                **self._meta([base_version], [version.version_id]),
            }

        return self._run(work)

    # -- queues ------------------------------------------------------------------------------

    def seed_queue(self, queue: str, items: list[dict[str, Any]]) -> None:
        def work(tx: _Txn) -> None:
            tx.connection.execute(
                "DELETE FROM public.queue_items WHERE queue_name = %s AND NOT claimed",
                (queue,),
            )
            for item in items:
                item_id = str(item.get("item_id", item.get("id", uuid4().hex)))
                tx.connection.execute(
                    """INSERT INTO public.queue_items (item_id, queue_name, payload, enqueue_seq)
                    VALUES (%s, %s, %s, nextval('public.queue_enqueue_seq'))
                    ON CONFLICT (item_id) DO NOTHING""",
                    (item_id, queue, Jsonb(item)),
                )

        self._run(work)

    def queue_claim(self, queue: str, fenced: Collection[str] = ()) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            row = tx.connection.execute(
                """SELECT item_id, payload FROM public.queue_items
                WHERE queue_name = %s AND NOT claimed
                ORDER BY enqueue_seq, item_id FOR UPDATE SKIP LOCKED LIMIT 1""",
                (queue,),
            ).fetchone()
            if row is None:
                raise StoreError("RB_NOT_FOUND", f"queue {queue} is empty")
            ref = object_ref("queue_item", cast(str, row[0]))
            if ref in fenced:  # D00-60: nothing is claimed or logged, the item stays the head
                raise fenced_claim(ref)
            seq = tx.append(
                "read",
                {"primitive": "queue_claim", "queue": queue, "claimed": ref, "versions": []},
            )
            tx.connection.execute(
                "UPDATE public.queue_items SET claimed = TRUE, claimed_seq = %s WHERE item_id = %s",
                (seq, row[0]),
            )
            return {"item": copy.deepcopy(row[1]), **self._meta(claimed=ref)}

        return self._run(work)

    def queue_complete(self, item: str, outcome: str) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            row = tx.connection.execute(
                """SELECT payload FROM public.queue_items
                WHERE item_id = %s AND claimed AND outcome IS NULL FOR UPDATE""",
                (item,),
            ).fetchone()
            if row is None:
                raise StoreError("RB_NOT_FOUND", f"queue item {item} is not claimed")
            version = self._write_version(
                tx,
                object_ref("queue_item", item),
                "queue_item",
                {"item_id": item, "item": row[0], "outcome": outcome},
                None,
                "create",
            )
            tx.connection.execute(
                "UPDATE public.queue_items SET outcome = %s WHERE item_id = %s", (outcome, item)
            )
            return {"ok": True, **self._meta(writes=[version.version_id])}

        return self._run(work)

    # -- documents ---------------------------------------------------------------------------

    def put_document(self, doc_id: str, document: dict[str, Any]) -> None:
        text = canonical_json(document)
        digest = hashlib.sha256(text).hexdigest()

        def work(tx: _Txn) -> None:
            tx.connection.execute(
                """INSERT INTO public.documents (doc_hash, source, content_ref)
                VALUES (%s, 'store', %s) ON CONFLICT (doc_hash) DO NOTHING""",
                (digest, text.decode()),
            )
            tx.connection.execute(
                """INSERT INTO public.store_documents (doc_id, doc_hash) VALUES (%s, %s)
                ON CONFLICT (doc_id) DO UPDATE SET doc_hash = EXCLUDED.doc_hash""",
                (doc_id, digest),
            )

        self._run(work)

    def doc_get(self, doc_id: str) -> dict[str, Any]:
        def work(tx: _Txn) -> dict[str, Any]:
            row = tx.connection.execute(
                """SELECT d.content_ref FROM public.store_documents s
                JOIN public.documents d ON d.doc_hash = s.doc_hash WHERE s.doc_id = %s""",
                (doc_id,),
            ).fetchone()
            if row is None:
                raise StoreError("RB_NOT_FOUND", f"no document {doc_id}")
            ref = object_ref("document", doc_id)
            tx.append("read", {"primitive": "doc_get", "documents": [ref], "versions": []})
            return {"document": json.loads(cast(str, row[0])), **self._meta([ref])}

        return self._run(work)

    # -- memory ------------------------------------------------------------------------------

    def memory_put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        record_key = f"memory:{key}"
        record = {"key": key, "value": value}

        def work(tx: _Txn) -> dict[str, Any]:
            tx.lock()
            current = tx.current(record_key)
            if current is not None and current.value is not None:
                version = self._write_version(
                    tx, record_key, "memory", record, current.version_id, "update"
                )
                return {
                    "key": record_key,
                    "record": copy.deepcopy(record),
                    "version": version.version_id,
                    **self._meta([current.version_id], [version.version_id]),
                }
            version = self._write_version(tx, record_key, "memory", record, None, "create")
            return {
                "key": record_key,
                "record": copy.deepcopy(record),
                "version": version.version_id,
                **self._meta(writes=[version.version_id]),
            }

        return self._run(work)

    # -- history -----------------------------------------------------------------------------

    def versions(self, key: str | None = None) -> list[Version]:
        """The persisted version history in log order, for :func:`replay_versions`."""
        where, params = ("", ()) if key is None else (" WHERE record_key = %s", (key,))
        with self._transaction() as tx:
            rows = tx.connection.execute(
                f"SELECT {_VERSION_COLUMNS} FROM public.versions{where} ORDER BY seq_no", params
            ).fetchall()
        return [_row_version(row) for row in rows]
