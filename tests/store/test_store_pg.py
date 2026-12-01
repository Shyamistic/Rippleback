"""PostgreSQL store: concurrency, conflicts, persistence. Needs RB_TEST_PG_DSN (marker `pg`)."""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest

from rippleback.store import PostgresStore, StoreError
from tests.store.storehelp import (
    DSN,
    PG_ONLY,
    assert_schema_valid,
    bodies,
    forward_references,
    reset_pg,
)

pytestmark = PG_ONLY


@pytest.fixture
def store() -> Iterator[PostgresStore]:
    assert DSN is not None
    instance = PostgresStore(DSN, pool_size=16)
    reset_pg()
    yield instance
    instance.close()


def invoice(number: str, status: str = "approved") -> dict[str, Any]:
    return {"invoice_number": number, "vendor_id": "V1", "status": status}


def run_concurrently(count: int, work: Callable[[int], object]) -> list[Any]:
    """Run `work(i)` on `count` threads released together; return each result or exception."""
    barrier = threading.Barrier(count)
    results: list[Any] = [None] * count

    def target(index: int) -> None:
        barrier.wait()
        try:
            results[index] = work(index)
        except BaseException as error:  # reported to the test, which asserts on it
            results[index] = error

    threads = [threading.Thread(target=target, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not any(thread.is_alive() for thread in threads), "a worker thread did not finish"
    return results


def drain(claimer: PostgresStore, queue: str) -> list[str]:
    claimed: list[str] = []
    while True:
        try:
            claimed.append(claimer.queue_claim(queue)["item"]["item_id"])
        except StoreError as error:
            assert error.code == "RB_NOT_FOUND"
            return claimed


def test_fifty_claimers_on_separate_connections_never_share_an_item(
    store: PostgresStore,
) -> None:
    assert DSN is not None
    item_ids = [f"queue_item:inv:{n:04d}" for n in range(300)]
    store.seed_queue("inv", [{"item_id": item, "n": n} for n, item in enumerate(item_ids)])
    claimers = [PostgresStore(DSN, pool_size=1, install_schema=False) for _ in range(50)]
    try:
        per_claimer = run_concurrently(50, lambda i: drain(claimers[i], "inv"))
    finally:
        for claimer in claimers:
            claimer.close()
    assert all(isinstance(result, list) for result in per_claimer), per_claimer
    everything = [item for claimed in per_claimer for item in claimed]
    assert Counter(everything) == Counter(item_ids), "an item was lost or handed out twice"
    assert sum(1 for claimed in per_claimer if claimed) > 1, "the claimers did not overlap"
    for claimed in per_claimer:
        assert claimed == sorted(claimed), "one claimer saw items out of FIFO order"
    # A9': the log's claim events follow enqueue order exactly.
    log = [
        body["payload"]["claimed"]
        for body in bodies(store)
        if body["payload"].get("primitive") == "queue_claim"
    ]
    assert log == [f"queue_item:inv_{n:04d}" for n in range(300)]
    assert forward_references(store) == []


def test_fifty_claimers_sharing_one_pool_get_fifty_distinct_items(store: PostgresStore) -> None:
    store.seed_queue("q", [{"item_id": f"item-{n:03d}"} for n in range(50)])
    results = run_concurrently(50, lambda _: store.queue_claim("q")["item"]["item_id"])
    assert all(isinstance(result, str) for result in results), results
    assert sorted(results) == [f"item-{n:03d}" for n in range(50)]
    with pytest.raises(StoreError) as empty:
        store.queue_claim("q")
    assert empty.value.code == "RB_NOT_FOUND"


def test_claim_skips_a_row_locked_by_another_session(store: PostgresStore) -> None:
    """FOR UPDATE SKIP LOCKED: a claimer never waits on, or takes, a row someone else holds."""
    assert DSN is not None
    store.seed_queue("q", [{"item_id": "first"}, {"item_id": "second"}])
    with psycopg.connect(DSN) as outsider:
        outsider.execute("SELECT 1 FROM public.queue_items WHERE item_id = 'first' FOR UPDATE")
        assert store.queue_claim("q")["item"]["item_id"] == "second"
        outsider.rollback()
    assert store.queue_claim("q")["item"]["item_id"] == "first"


def test_concurrent_writes_from_one_base_commit_exactly_once(store: PostgresStore) -> None:
    created = store.create("invoice", invoice("INV-1"))

    def attempt(index: int) -> str:
        return str(
            store.write("invoice:INV-1", created["version"], invoice("INV-1", f"s{index}"))[
                "version"
            ]
        )

    results = run_concurrently(20, attempt)
    winners = [r for r in results if isinstance(r, str)]
    losers = [r for r in results if isinstance(r, StoreError)]
    assert len(winners) == 1 and len(losers) == 19, results
    assert {loser.code for loser in losers} == {"RB_CONFLICT"}
    assert all(loser.derived_from == winners for loser in losers)
    history = store.versions("invoice:INV-1")
    assert [v.version_id for v in history] == [created["version"], winners[0]]
    assert history[1].previous == created["version"]
    assert [v.status for v in history] == ["superseded", "live"]


def test_stale_write_from_a_second_connection_returns_rb_conflict(store: PostgresStore) -> None:
    assert DSN is not None
    created = store.create("invoice", invoice("INV-1"))
    other = PostgresStore(DSN, install_schema=False)
    try:
        seen = other.get("invoice:INV-1")["version"]
        store.write("invoice:INV-1", created["version"], invoice("INV-1", "paid"))
        with pytest.raises(StoreError) as stale:
            other.write("invoice:INV-1", seen, invoice("INV-1", "closed"))
        assert stale.value.code == "RB_CONFLICT"
        with pytest.raises(StoreError) as stale_delete:
            other.delete("invoice:INV-1", seen)
        assert stale_delete.value.code == "RB_CONFLICT"
        assert other.get("invoice:INV-1")["record"]["status"] == "paid"
    finally:
        other.close()


def test_mixed_concurrent_traffic_keeps_the_chain_and_read_order_valid(
    store: PostgresStore,
) -> None:
    for n in range(10):
        store.create("invoice", invoice(f"INV-{n}"))

    def work(index: int) -> int:
        done = 0
        for round_number in range(5):
            key = f"invoice:INV-{(index + round_number) % 10}"
            try:
                current = store.get(key)
                store.write(key, current["version"], {**current["record"], "status": f"t{index}"})
                done += 1
            except StoreError as error:
                assert error.code == "RB_CONFLICT"
            store.query("invoice", {"op": "eq", "field": "status", "value": "approved"})
        return done

    results = run_concurrently(16, work)
    assert all(isinstance(result, int) for result in results), results
    assert store.ledger.verify_chain().valid
    assert forward_references(store) == []
    assert_schema_valid(store)
    for n in range(10):
        history = store.versions(f"invoice:INV-{n}")
        assert [v.previous for v in history[1:]] == [v.version_id for v in history[:-1]]


def test_database_rejects_two_versions_with_the_same_base(store: PostgresStore) -> None:
    """Defense in depth below the lock: the schema makes a version history linear."""
    assert DSN is not None
    created = store.create("invoice", invoice("INV-1"))
    store.write("invoice:INV-1", created["version"], invoice("INV-1", "paid"))
    with psycopg.connect(DSN) as connection, pytest.raises(psycopg.errors.UniqueViolation):
        connection.execute(
            """INSERT INTO public.versions (version_id, record_key, seq_no, value_json, value_hash,
            prev_version_id, writer_event, status)
            SELECT 'version:forged', record_key, seq_no, value_json, value_hash, prev_version_id,
                   writer_event, 'live'
            FROM public.versions WHERE prev_version_id = %s""",
            (created["version"],),
        )


def test_state_survives_reopening_the_database(store: PostgresStore) -> None:
    assert DSN is not None
    first = store.create("invoice", invoice("INV-1"))
    deleted = store.create("invoice", invoice("INV-2"))
    store.delete("invoice:INV-2", deleted["version"])
    store.seed_queue("q", [{"item_id": "a"}, {"item_id": "b"}])
    store.queue_claim("q")
    store.put_document("document:" + "cd" * 32, {"text": "hello"})
    store.memory_put("m", {"v": 1})
    store.close()

    reopened = PostgresStore(DSN)
    try:
        assert reopened.get("invoice:INV-1")["version"] == first["version"]
        with pytest.raises(StoreError) as gone:
            reopened.get("invoice:INV-2")
        assert gone.value.code == "RB_NOT_FOUND" and len(gone.value.derived_from) == 1
        assert reopened.queue_claim("q")["item"]["item_id"] == "b"
        with pytest.raises(StoreError):
            reopened.queue_claim("q")
        assert reopened.doc_get("document:" + "cd" * 32)["document"] == {"text": "hello"}
        assert reopened.memory_get("m")["record"] == {"key": "m", "value": {"v": 1}}
        assert reopened.ledger.verify_chain().valid
    finally:
        reopened.close()


def test_predicate_reads_and_reads_are_persisted_in_the_ledger_tables(
    store: PostgresStore,
) -> None:
    assert DSN is not None
    a = store.create("invoice", invoice("A"))["version"]
    store.create("invoice", invoice("B", "paid"))
    store.get("invoice:A")
    result = store.query("invoice", {"op": "eq", "field": "status", "value": "approved"})
    with psycopg.connect(DSN) as connection:
        rows = connection.execute(
            'SELECT "table", predicate_json, mutable_fields, result_versions '
            "FROM public.predicate_reads"
        ).fetchall()
        reads = connection.execute(
            "SELECT version_id FROM public.reads ORDER BY event_seq"
        ).fetchall()
    assert len(rows) == 1
    table, predicate, mutable, result_versions = rows[0]
    assert table == "invoice" and predicate["fields"] == ["status"]
    assert mutable == ["status"] and result_versions == [a]
    assert [r["version"] for r in result["records"]] == [a]
    assert [row[0] for row in reads] == [a, a]


def test_provisional_positions_stay_unique_when_the_sequence_is_behind_the_stored_versions(
    store: PostgresStore,
) -> None:
    """Seeding writes versions at ledger positions; the sequence behind the gateway's provisional
    positions may still be lower. Two reads must not share a predicate id then."""
    assert DSN is not None
    for n in range(5):
        store.create_with_key("invoice", f"invoice:INV-{n}", invoice(f"INV-{n}"))
    with psycopg.connect(DSN, autocommit=True) as connection:
        connection.execute("ALTER SEQUENCE public.store_event_seq RESTART")
    predicate = {"op": "eq", "field": "status", "value": "approved"}
    ids = []
    with store.collect():
        for _ in range(4):
            ids.append(store.query("invoice", predicate)["_meta"]["rippleback"]["predicate_id"])
    assert len(set(ids)) == 4, ids
    numbers = [int(pid.removeprefix("pr_")) for pid in ids]
    assert numbers == sorted(numbers) and numbers[0] > 5
