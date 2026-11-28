"""PostgreSQL integration and acceptance tests for W01."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from statistics import median

import psycopg
import pytest

from rippleback.ledger import EventIn, PostgresLedger

DSN = os.environ.get("RB_TEST_PG_DSN")
pytestmark = [
    pytest.mark.pg,
    pytest.mark.skipif(DSN is None, reason="RB_TEST_PG_DSN is not set"),
]


def make_event(number: int, kind: str = "tool_result") -> EventIn:
    return EventIn(
        ts="2026-11-27T09:00:00Z",
        agent_id="agent_a",
        task_id=f"task_{number}",
        kind=kind,
        payload=(
            {
                "task": "task:start",
                "role": "worker",
                "config_version": "cfg_1",
                "context_id": f"ctx_{number}",
            }
            if kind == "task_start"
            else {
                "call_id": f"call_{number}",
                "tool": "store.get",
                "status": "ok",
                "result_hash": f"{number:064x}",
                "derived_from": [],
            }
        ),
    )


@pytest.fixture
def pg_ledger() -> Iterator[PostgresLedger]:
    assert DSN is not None
    ledger = PostgresLedger(DSN)
    ledger.install_schema()
    with psycopg.connect(DSN) as connection:
        connection.execute("TRUNCATE TABLE public.events CASCADE")
        connection.commit()
    yield ledger
    ledger.close()


def test_postgres_append_group_and_verify_ten_thousand(pg_ledger: PostgresLedger) -> None:
    for start in range(0, 10_000, 100):
        pg_ledger.append_many([make_event(number) for number in range(start, start + 100)])

    report = pg_ledger.verify_chain()

    assert report.valid
    assert report.events_checked == 10_000
    assert pg_ledger.head is not None
    assert pg_ledger.head.seq == 10_000


def test_postgres_append_latency_p50_and_p95(
    pg_ledger: PostgresLedger, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(20):
        pg_ledger.append(make_event(number))
    samples: list[float] = []
    for number in range(20, 320):
        started = time.perf_counter()
        pg_ledger.append(make_event(number))
        samples.append((time.perf_counter() - started) * 1000)

    ordered = sorted(samples)
    p50 = median(ordered)
    p95 = ordered[int(len(ordered) * 0.95) - 1]
    print(f"Postgres append latency: p50={p50:.3f} ms, p95={p95:.3f} ms, n={len(samples)}")
    capsys.readouterr()
    assert p50 < 3.0


def test_gateway_role_can_insert_but_cannot_update_or_delete(pg_ledger: PostgresLedger) -> None:
    assert DSN is not None
    with psycopg.connect(DSN) as connection:
        connection.execute("SET ROLE rippleback_gateway")
        gateway_ledger = PostgresLedger(connection=connection)
        gateway_ledger.append(make_event(1))
        connection.commit()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("UPDATE public.events SET kind = 'alert' WHERE seq = 1")
        connection.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("DELETE FROM public.events WHERE seq = 1")
        connection.rollback()

    report = pg_ledger.verify_chain()
    assert report.valid
    assert report.events_checked == 1


def test_admin_edit_is_detected_by_verify(pg_ledger: PostgresLedger) -> None:
    assert DSN is not None
    pg_ledger.append(make_event(1))
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "UPDATE public.events SET payload = '{\"edited\": true}'::jsonb WHERE seq = 1"
        )
        connection.commit()

    report = pg_ledger.verify_chain()

    assert not report.valid
    assert any(error.code == "E_PAYLOAD_HASH" for error in report.errors)


def test_task_start_and_end_kinds_are_stored(pg_ledger: PostgresLedger) -> None:
    pg_ledger.append(make_event(1, "task_start"))
    pg_ledger.append(
        EventIn(
            ts="2026-11-27T09:00:01Z",
            agent_id="agent_a",
            task_id="task_1",
            kind="task_end",
            payload={"task": "task:1", "status": "ok"},
        )
    )

    report = pg_ledger.verify_chain()

    assert report.valid
    assert [event["kind"] for event in pg_ledger.events()] == ["task_start", "task_end"]


def test_approval_kind_is_stored(pg_ledger: PostgresLedger) -> None:
    pg_ledger.append(
        EventIn(
            ts="2026-11-27T09:00:02Z",
            kind="approval",
            payload={
                "approval_id": "ap_1",
                "incident_id": "inc_1",
                "decision": "granted",
                "scope": "plan",
                "target": None,
                "approved_by": "operator",
                "damage_set_hash": "0" * 64,
            },
        )
    )

    report = pg_ledger.verify_chain()

    assert report.valid
    assert pg_ledger.events()[0]["kind"] == "approval"
