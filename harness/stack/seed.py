"""Load the finance workload and the monitor's canaries into the PostgreSQL store.

This is the harness's setup, done once before the gateway starts. The store writes each record as
a version, and the events it would append are collected and dropped: a seeded version has no
writer event (D00-40), the gateway's chain starts with the first task, and the closure finds a
seeded version through the version table (`rippleback.gateway.wiring.version_table`). Seed events in
the chain would be `write` events that name no task, which the closure rejects as malformed.
Nothing here is an agent tool (`contracts/tools.md` has no enqueue or upload).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

import psycopg

from agents.network.invoices import eight_agent_queues
from harness.generators.g1 import G1Workload, generate
from rippleback.monitor import canary_records
from rippleback.store import PostgresStore, Store

DEFAULT_SEED = 20261209
VENDORS = 40


def build_workload(seed: int = DEFAULT_SEED, invoices: int = 200) -> G1Workload:
    return generate(seed, invoices=invoices, vendors=VENDORS, shared_reference_fanout=4)


@dataclass(frozen=True)
class Seeded:
    records: int
    documents: int
    queue_items: int
    already: bool = False


def seed_store(store: Store, workload: G1Workload, canary_seed: int) -> Seeded:
    """Records, canary traps, documents and the four queues, through the store's methods."""
    store.prepare_for_gateway()  # versions are numbered by the store, not by the events table
    with store.collect():
        return _seed(store, workload, canary_seed)


def _seed(store: Store, workload: G1Workload, canary_seed: int) -> Seeded:
    records = 0
    for record in workload.records:
        store.create_with_key(record.table, record.key, copy.deepcopy(record.value))
        records += 1
    for trap in canary_records(canary_seed):
        store.create_with_key(trap.table, trap.key, copy.deepcopy(dict(trap.value)))
        records += 1
    for document in workload.documents:
        store.put_document(
            document.doc_id,
            {
                "doc_id": document.doc_id,
                "invoice_key": document.invoice_key,
                "html": document.html,
                "text": document.text,
            },
        )
    items = 0
    for queue_name, queue in workload.queues.items():
        store.seed_queue(
            queue_name,
            [{"item_id": item.item_id, "invoice_key": item.invoice_key} for item in queue],
        )
        items += len(queue)
    # The eight-agent network's queues (inbox, reconciler, reporter) beside the four-agent ones.
    for queue_name, entries in eight_agent_queues(workload).items():
        store.seed_queue(queue_name, entries)
    return Seeded(records, len(workload.documents), items)


def seed_postgres(dsn: str, seed: int = DEFAULT_SEED, invoices: int = 200) -> Seeded:
    """Seed an empty database; a database that already holds versions is left alone."""
    store = PostgresStore(dsn)
    try:
        with psycopg.connect(dsn, autocommit=True) as connection:
            row = connection.execute("SELECT count(*) FROM public.versions").fetchone()
        if row is not None and row[0]:
            return Seeded(0, 0, 0, already=True)
        return seed_store(store, build_workload(seed, invoices), seed)
    finally:
        store.close()


def main() -> int:
    """`python -m harness.stack.seed`: seed the compose stack's store once (a compose service).

    Reads RB_PG_DSN, RB_WORKLOAD_SEED and RB_WORKLOAD_INVOICES. A store that holds versions is left
    alone, so a restart or a reboot never seeds twice. The gateway starts after this has finished,
    so the baseline it snapshots on its first start is the seeded store.
    """
    import os

    seeded = seed_postgres(
        os.environ["RB_PG_DSN"],
        int(os.environ.get("RB_WORKLOAD_SEED") or DEFAULT_SEED),
        int(os.environ.get("RB_WORKLOAD_INVOICES") or 200),
    )
    print("store already seeded" if seeded.already else f"store seeded: {seeded}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
