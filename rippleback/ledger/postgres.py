"""PostgreSQL-backed single-writer ledger."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Any, cast

import psycopg
from psycopg import Connection
from psycopg.types.json import Jsonb

from .hashing import GENESIS_HASH, seal_event
from .models import ChainReport, EventIn, EventMapping, EventRef
from .verification import verify_events

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def install_schema(connection: Connection[Any], schema_path: Path = _SCHEMA_PATH) -> None:
    """Install the idempotent ledger schema on an administrator connection."""
    connection.execute(schema_path.read_text(encoding="utf-8"))
    connection.commit()


def _row_to_event(row: Sequence[object]) -> dict[str, object]:
    (
        seq,
        ts,
        agent_id,
        task_id,
        kind,
        epoch,
        payload,
        payload_hash_value,
        payload_ref,
        previous_hash,
        hash_value,
    ) = row
    event: dict[str, object] = {
        "seq": seq,
        "ts": ts,
        "agent_id": agent_id,
        "task_id": task_id,
        "kind": kind,
        "payload": payload,
        "payload_hash": payload_hash_value,
        "prev_hash": previous_hash,
        "hash": hash_value,
    }
    if epoch:
        event["epoch"] = epoch
    if payload_ref is not None:
        event["payload_ref"] = payload_ref
    return event


class PostgresLedger:
    """A persistent ledger whose append path is serialized and group-committed."""

    def __init__(
        self,
        dsn: str | None = None,
        *,
        connection: Connection[Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if connection is not None and dsn is not None:
            raise ValueError("pass either dsn or connection, not both")
        if connection is None and dsn is None:
            raise ValueError("a PostgreSQL DSN or connection is required")
        self._connection = connection or psycopg.connect(cast(str, dsn))
        self._owns_connection = connection is None
        self._lock = RLock()
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def connection(self) -> Connection[Any]:
        """Expose the connection for integration tests and administrative setup."""
        return self._connection

    def close(self) -> None:
        """Close the connection when this ledger created it."""
        if self._owns_connection and not self._connection.closed:
            self._connection.close()

    def __enter__(self) -> PostgresLedger:
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    def install_schema(self, schema_path: Path = _SCHEMA_PATH) -> None:
        """Install the schema using this connection."""
        with self._lock:
            install_schema(self._connection, schema_path)

    def append(self, event: EventIn | EventMapping) -> EventRef:
        """Seal, commit and return one event reference."""
        return self.append_many([event])[0]

    def append_many(self, events: Sequence[EventIn | EventMapping]) -> tuple[EventRef, ...]:
        """Append a group in one transaction, providing group commit."""
        if not events:
            return ()
        with self._lock:
            refs: list[EventRef] = []
            try:
                head_row = self._connection.execute(
                    "SELECT seq, hash FROM public.ledger_head()"
                ).fetchone()
                previous = GENESIS_HASH if head_row is None else cast(str, head_row[1])
                next_seq = 1 if head_row is None else cast(int, head_row[0]) + 1
                for event in events:
                    sealed = seal_event(event, next_seq, previous)
                    result = self._connection.execute(
                        """
                        SELECT seq, hash
                        FROM public.append_event(
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            next_seq,
                            cast(str, sealed["ts"]),
                            sealed.get("agent_id"),
                            sealed.get("task_id"),
                            cast(str, sealed["kind"]),
                            cast(int, sealed.get("epoch", 0)),
                            Jsonb(sealed["payload"]),
                            cast(str, sealed["payload_hash"]),
                            sealed.get("payload_ref"),
                            cast(str, sealed["prev_hash"]),
                            cast(str, sealed["hash"]),
                        ),
                    ).fetchone()
                    if result is None:
                        raise RuntimeError("append_event did not return an event reference")
                    refs.append(EventRef(cast(int, result[0]), cast(str, result[1])))
                    previous = cast(str, sealed["hash"])
                    next_seq += 1
                self._connection.commit()
            except BaseException:
                self._connection.rollback()
                raise
            return tuple(refs)

    def events(self, from_seq: int = 1, to_seq: int | None = None) -> tuple[dict[str, object], ...]:
        """Return sealed events in sequence order."""
        clauses = ["seq >= %s"]
        params: list[object] = [from_seq]
        if to_seq is not None:
            clauses.append("seq <= %s")
            params.append(to_seq)
        query = f"""
            SELECT seq, ts, agent_id, task_id, kind, epoch, payload, payload_hash,
                   payload_ref, prev_hash, hash
            FROM public.events
            WHERE {" AND ".join(clauses)}
            ORDER BY seq
        """
        with self._lock:
            rows = self._connection.execute(query, params).fetchall()
            self._connection.rollback()
        return tuple(_row_to_event(row) for row in rows)

    def get_event(self, seq: int) -> dict[str, object] | None:
        """Return one sealed event, if present."""
        events = self.events(seq, seq)
        return events[0] if events else None

    def verify_chain(self, from_seq: int = 1, to_seq: int | None = None) -> ChainReport:
        """Verify the requested chain range from the persisted rows."""
        if from_seq < 1:
            raise ValueError("from_seq must be positive")
        prior = max(1, from_seq - 1)
        events = self.events(prior, to_seq)
        return verify_events(events, from_seq, to_seq)

    @property
    def head(self) -> EventRef | None:
        """Return the current head using the definer-owned head function."""
        with self._lock:
            row = self._connection.execute("SELECT seq, hash FROM public.ledger_head()").fetchone()
            self._connection.rollback()
        if row is None:
            return None
        return EventRef(cast(int, row[0]), cast(str, row[1]))

    def export_bundle(self, incident_id: str, destination: Path | str | None = None) -> Path:
        """Export this ledger's event log as the event-log portion of a bundle."""
        from .export import write_event_bundle

        return write_event_bundle(
            self.events(), incident_id, destination, created_at=self._clock().isoformat()
        )
