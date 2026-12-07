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
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import psycopg

from rippleback.closure import VersionMeta
from rippleback.closure.events import WriteOp
from rippleback.effects.bank_client import BankClient
from rippleback.ledger import PostgresLedger
from rippleback.llmproxy.gateway_hook import from_env as payload_hook_from_env
from rippleback.monitor import Monitor, MonitorConfig, SeenRecord, canary_records
from rippleback.monitor.llm_monitor import LlmMonitor
from rippleback.receipt.twin import TwinState
from rippleback.repair.journal import CallJournal
from rippleback.repair.reads import RepairReads
from rippleback.repair.real import RealWorld, release_loop
from rippleback.repair.service import RepairService

from .app import Gateway, build_gateway
from .config import GatewaySettings
from .control_admin import attach_admin
from .persist import ContainmentStore
from .policy import CallView, Decision, PolicyChain, PolicyHook, ResultView, TaskView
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


class ObserveRepair:
    """The monitor as the gateway's policy hook, with one change for repair epochs.

    A task of a repair epoch is the gateway's own: its as-of reads are not the agent's calls, and
    a repair's writes are checked by the receipt, not by detection rules (D00-38, D00-67). So the
    monitor does not judge them (`start` and `pre` allow, `post` ignores the decision), but it still
    sees what they wrote, so its picture of the vendor master and the ledger stays true after the
    repair and the next clean task is not alarmed by the restored data."""

    def __init__(self, monitor: Monitor) -> None:
        self.monitor = monitor

    async def start(self, task: TaskView) -> Decision:
        return Decision() if task.epoch > 0 else await self.monitor.start(task)

    async def pre(self, call: CallView) -> Decision:
        return Decision() if call.epoch > 0 else await self.monitor.pre(call)

    async def post(self, call: CallView, result: ResultView) -> Decision:
        decision = await self.monitor.post(call, result)
        return Decision() if call.epoch > 0 else decision


def build_monitor(dsn: str | None, seed: int) -> Monitor:
    traps = canary_records(seed)
    config = MonitorConfig().with_canaries(
        [record.key for record in traps],
        [str(r.value["account_id"]) for r in traps if r.table == "vendor_bank_account"],
    )
    # Incident and alert ids carry the boot time. The ledger outlives a restart (a reset restarts
    # the gateway), and an id that came back as incident-w14-0001 would join the new incident to
    # the fence, the repair steps and the receipt of the one before it.
    config = replace(config, id_prefix=f"w14b{datetime.now(UTC).strftime('%m%d%H%M%S')}")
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
    head = ledger.head if ledger is not None else None
    if head is not None:
        # Identifiers are `<prefix>-<run>-<counter>` and the counter starts again with the
        # process. A gateway that resumes a chain must not mint a task id the chain already holds,
        # so the run part names the position the chain had when this process started.
        settings = replace(settings, seed=f"{settings.seed}-resume-{head.seq}")
    hooks: list[PolicyHook] = []
    if monitor is not None:
        hooks.append(ObserveRepair(monitor))
    reporter = payload_hook_from_env(os.environ)  # tells the LLM proxy what each task was given
    if reporter is not None:
        hooks.append(reporter)
    policy = hooks[0] if len(hooks) == 1 else PolicyChain(hooks) if hooks else None
    gateway = build_gateway(settings, ledger=ledger, policy=policy)
    gateway.agent_api.honeypot_key = settings.honeypot_key
    if settings.pg_dsn:
        core = gateway.core
        core.containment.fences.set_version_table(version_table(settings.pg_dsn))
        # What the ledger and the database keep survives a restart: the fences are rebuilt from
        # their events, the ladder and the quarantined agents from their saved row.
        restored = core.containment.fences.restore()
        state = ContainmentStore(settings.pg_dsn, core)
        state.restore()
        state.attach()
        logger.warning("gateway state restored", extra={"fences": restored})
        if settings.effects_url:
            attach_repair(gateway, settings, settings.pg_dsn, settings.effects_url)
    attach_admin(gateway, settings.pg_dsn)
    if settings.pg_dsn:

        async def warm() -> None:
            await keep_indexes_warm(gateway)

        gateway.background.append(warm)
    if monitor is not None:
        gateway.core.on_release.append(monitor.forget_agent)
        reviewer = LlmMonitor.from_env(os.environ, monitor, gateway.core)  # RB_LLM_MONITOR=on
        if reviewer is not None:
            reviewer.attach()
            logger.warning("llm monitor on", extra={"model": reviewer.reviewer.config.model})
    return gateway


async def keep_indexes_warm(gateway: Gateway, interval: float = 2.0) -> None:
    """Read new ledger events into the alert, task and incident indexes as they arrive (R15).

    The control API's reads then cost what was appended since the last pass, and the first read
    after a start does not have to scan the ledger while a judge waits. Each pass reads in chunks
    that let the event loop answer between them."""
    import asyncio

    while True:
        try:
            ops = gateway.control_api.ops
            await ops.index.refresh()
            reads = ops.incident_reads
            tail = getattr(getattr(reads, "service", None), "tail", None)
            if tail is not None:
                await tail.warm()
        except asyncio.CancelledError:
            raise
        except Exception:  # a failed pass is tried again; reads still work without it
            logger.exception("index warm-up failed")
        await asyncio.sleep(interval)


class PgTwin:
    """The fault-free twin of the incident under repair, read from PostgreSQL.

    The harness that ran the paired fault-free scenario writes its final state to the table
    `rb_twin` (name `current`); the gateway reads it when it builds a receipt. A table with no row
    means no twin: the receipt carries none and check 8 is skipped.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        with psycopg.connect(dsn, autocommit=True) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS public.rb_twin "
                "(name TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )

    async def load(self) -> TwinState | None:
        rows = _rows(self._dsn, "SELECT value FROM public.rb_twin WHERE name = 'current'")
        return TwinState.from_json(str(rows[0][0])) if rows else None


def attach_repair(gateway: Gateway, settings: GatewaySettings, dsn: str, effects_url: str) -> None:
    """Repair on the real stack: the call journal, the redo router, the release loop and the
    `RepairService` behind the control API's preview, approve, execute and rollback routes."""
    core = gateway.core
    bank = BankClient(settings.bank_url) if settings.bank_url else None
    world = RealWorld(core, dsn=dsn, effects_url=effects_url, bank=bank, journal=CallJournal(dsn))
    service = RepairService(
        world, twin=PgTwin(dsn).load, floor=lambda: gateway.control_api.ops.floor
    )
    gateway.control_api.repair = service
    gateway.control_api.incident_reads = RepairReads(service)
    interval = settings.release_interval

    async def release() -> None:
        await release_loop(world, interval, logger.warning)

    gateway.background.append(release)
    logger.warning("repair attached", extra={"effects": effects_url, "release_every_s": interval})
