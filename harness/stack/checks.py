"""What the stack recorded, read straight from PostgreSQL: state, invariants, ledger and alerts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg

from harness.generators.g1 import evaluate_finance_invariants
from rippleback.ledger import PostgresLedger


def _rows(dsn: str, query: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(dsn, autocommit=True) as connection:
        return connection.execute(query).fetchall()  # type: ignore[arg-type]


def snapshot(dsn: str) -> dict[str, dict[str, dict[str, Any]]]:
    """The live, non-deleted records by table and key."""
    state: dict[str, dict[str, dict[str, Any]]] = {}
    rows = _rows(
        dsn,
        "SELECT record_key, value_json FROM public.versions "
        "WHERE status = 'live' AND value_json IS NOT NULL",
    )
    for key, value in rows:
        state.setdefault(str(key).split(":", 1)[0], {})[str(key)] = dict(value)
    return state


def invariants(dsn: str) -> dict[str, str]:
    """The five D00-17 finance invariants over the live state: id to status."""
    return {r.invariant_id: r.status for r in evaluate_finance_invariants(snapshot(dsn))}


@dataclass(frozen=True)
class LedgerState:
    head_seq: int
    head_hash: str
    chain_valid: bool
    events_checked: int
    errors: int


def ledger_state(dsn: str) -> LedgerState:
    """Head and a full hash-chain verification, as `ledger verify` computes them."""
    ledger = PostgresLedger(dsn)
    try:
        head = ledger.head
        report = ledger.verify_chain()
    finally:
        ledger.close()
    assert head is not None, "the ledger is empty"
    return LedgerState(head.seq, head.hash, report.valid, report.events_checked, len(report.errors))


def event_counts(dsn: str) -> dict[str, int]:
    rows = _rows(dsn, "SELECT kind, count(*) FROM public.events GROUP BY kind")
    return {str(kind): int(count) for kind, count in rows}


def task_outcomes(dsn: str) -> dict[str, int]:
    """`task_end` statuses; a task that started and never ended shows as `open`."""
    rows = _rows(
        dsn,
        "SELECT payload->>'status', count(*) FROM public.events WHERE kind = 'task_end' GROUP BY 1",
    )
    outcomes = {str(status): int(count) for status, count in rows}
    started = _rows(dsn, "SELECT count(*) FROM public.events WHERE kind = 'task_start'")[0][0]
    outcomes["open"] = int(started) - sum(outcomes.values())
    return outcomes


def alerts(dsn: str) -> list[dict[str, Any]]:
    rows = _rows(dsn, "SELECT seq, task_id, payload FROM public.events WHERE kind = 'alert'")
    return [{"seq": int(seq), "task_id": task, **dict(payload)} for seq, task, payload in rows]


def event_hash_at(dsn: str, seq: int) -> str:
    rows = _rows(dsn, f"SELECT hash FROM public.events WHERE seq = {int(seq)}")
    return str(rows[0][0]) if rows else ""


def invoice_statuses(dsn: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key, record in snapshot(dsn).get("invoice", {}).items():
        if key.startswith("invoice:"):
            status = str(record.get("status"))
            counts[status] = counts.get(status, 0) + 1
    return counts
