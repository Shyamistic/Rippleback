"""What the gateway process connects at start: ledger, monitor and version table.

`python -m rippleback.gateway` calls `build_from_settings`. Tests build gateways with
`app.build_gateway` directly and pass their own ledger, so nothing here is on that path.

- `RB_PG_DSN` set: events go to `PostgresLedger`, on the same database the store uses, so a
  seed written through the store's direct mode (which appends events to the same `events` table)
  is already in the gateway's chain when the gateway starts.
- `RB_WORKLOAD_SEED` set: the monitor is the gateway's policy hook. It is primed at start with the
  live reference records (the vendor master, purchase orders and goods receipts) and given that
  seed's canaries.
- The closure's version table is read from the store's `versions` table, so a fence can name a
  seeded version as a root (D00-40: a seeded version has no writer event).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from typing import Any

import psycopg

from rippleback.closure import VersionMeta
from rippleback.closure.events import WriteOp
from rippleback.ledger import PostgresLedger
from rippleback.llmproxy.gateway_hook import from_env as payload_hook_from_env
from rippleback.monitor import Monitor, MonitorConfig, SeenRecord, canary_records

from .app import Gateway, build_gateway
from .config import GatewaySettings
from .control_admin import attach_admin
from .policy import PolicyChain, PolicyHook
from .sources import SystemClock

logger = logging.getLogger(__name__)

# The store and the ledger install their schemas under this advisory lock (store/postgres.py).
SCHEMA_LOCK = 834736219
REFERENCE_TABLES = ("vendor", "vendor_bank_account", "purchase_order", "goods_receipt")


def open_ledger(dsn: str, *, synchronous_commit: bool = False) -> PostgresLedger:
    """The persistent ledger, with the schema installed (idempotent)."""
    ledger = PostgresLedger(dsn, synchronous_commit=synchronous_commit)
    connection = ledger.connection
    connection.execute("SELECT pg_advisory_lock(%s)", (SCHEMA_LOCK,))
    try:
        ledger.install_schema()
    finally:
        connection.execute("SELECT pg_advisory_unlock(%s)", (SCHEMA_LOCK,))
    return ledger


def _rows(dsn: str, query: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(dsn, autocommit=True) as connection:
        return connection.execute(query).fetchall()


def reference_records(dsn: str) -> Iterator[SeenRecord]:
    """The live version of every reference record, as the monitor's priming data."""
    tables = ", ".join(f"'{table}'" for table in REFERENCE_TABLES)
    query = (
        "SELECT record_key, split_part(record_key, ':', 1), value_json, version_id "
        "FROM public.versions WHERE status = 'live' AND value_json IS NOT NULL "
        f"AND split_part(record_key, ':', 1) IN ({tables})"
    )
    for key, table, value, version in _rows(dsn, query):
        yield SeenRecord(str(key), str(table), dict(value), str(version))


def version_table(dsn: str) -> Callable[[], list[VersionMeta]]:
    """The store's versions as the closure's version table, read when a fence needs it."""

    def read() -> list[VersionMeta]:
        writers = {
            str(version): int(seq)
            for version, seq in _rows(
                dsn,
                "SELECT payload->>'version', seq FROM public.events "
                "WHERE kind = 'write' AND task_id IS NOT NULL",
            )
        }
        table: list[VersionMeta] = []
        rows = _rows(
            dsn,
            "SELECT version_id, record_key, split_part(record_key, ':', 1), prev_version_id, "
            "value_json IS NULL FROM public.versions",
        )
        for version, key, name, previous, deleted in rows:
            op: WriteOp = "delete" if deleted else "create" if previous is None else "update"
            table.append(VersionMeta(str(version), str(key), str(name), op, writers.get(version)))
        return table

    return read


def build_monitor(dsn: str | None, seed: int) -> Monitor:
    traps = canary_records(seed)
    config = MonitorConfig().with_canaries(
        [record.key for record in traps],
        [str(r.value["account_id"]) for r in traps if r.table == "vendor_bank_account"],
    )
    monitor = Monitor(config, clock=SystemClock())
    if dsn is not None:
        records = list(reference_records(dsn))
        monitor.prime(records)
        logger.info("monitor primed", extra={"records": len(records), "canary_seed": seed})
        if not records:
            logger.warning("the vendor master is empty: seed the store before the gateway starts")
    return monitor


def build_from_settings(settings: GatewaySettings) -> Gateway:
    ledger = (
        open_ledger(settings.pg_dsn, synchronous_commit=settings.ledger_sync)
        if settings.pg_dsn
        else None
    )
    monitor = (
        build_monitor(settings.pg_dsn, settings.workload_seed)
        if settings.workload_seed is not None
        else None
    )
    hooks: list[PolicyHook] = []
    if monitor is not None:
        hooks.append(monitor)
    reporter = payload_hook_from_env(os.environ)  # tells the LLM proxy what each task was given
    if reporter is not None:
        hooks.append(reporter)
    policy = hooks[0] if len(hooks) == 1 else PolicyChain(hooks) if hooks else None
    gateway = build_gateway(settings, ledger=ledger, policy=policy)
    if settings.pg_dsn:
        gateway.core.containment.fences.set_version_table(version_table(settings.pg_dsn))
    attach_admin(gateway, settings.pg_dsn)
    return gateway
