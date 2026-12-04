"""The witness's view of the ledger: SELECT on `public.events` through its own database role."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import psycopg

_COLUMNS = (
    "seq, ts, agent_id, task_id, kind, epoch, payload, payload_hash, payload_ref, prev_hash, hash"
)


def _event(row: Sequence[Any]) -> dict[str, Any]:
    seq, ts, agent_id, task_id, kind, epoch, payload, payload_hash, payload_ref, prev, hash_ = row
    event: dict[str, Any] = {
        "seq": seq,
        "ts": ts,
        "agent_id": agent_id,
        "task_id": task_id,
        "kind": kind,
        "payload": payload,
        "payload_hash": payload_hash,
        "prev_hash": prev,
        "hash": hash_,
    }
    if epoch:
        event["epoch"] = epoch
    if payload_ref is not None:
        event["payload_ref"] = payload_ref
    return event


class PostgresSource:
    """Reads with a short-lived connection per call; it never writes."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def head(self) -> tuple[int, str] | None:
        with psycopg.connect(self._dsn) as connection:
            row = connection.execute(
                "SELECT seq, hash FROM public.events ORDER BY seq DESC LIMIT 1"
            ).fetchone()
        return None if row is None else (int(row[0]), str(row[1]))

    def hash_at(self, seq: int) -> str | None:
        with psycopg.connect(self._dsn) as connection:
            row = connection.execute("SELECT hash FROM public.events WHERE seq = %s", (seq,))
            found = row.fetchone()
        return None if found is None else str(found[0])

    def events(self, after_seq: int, limit: int) -> list[dict[str, Any]]:
        query = f"SELECT {_COLUMNS} FROM public.events WHERE seq > %s ORDER BY seq LIMIT %s"
        with psycopg.connect(self._dsn) as connection:
            rows = connection.execute(query, (after_seq, limit)).fetchall()
        return [_event(row) for row in rows]
