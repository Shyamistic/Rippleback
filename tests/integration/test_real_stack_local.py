"""The four scripted agents through the real gateway, store server and effect server (R2a).

Over loopback HTTP in one process: the agents open a task per run with their own token, the monitor
sits in the gateway's policy chain, and the ledger is the gateway's own. With RB_TEST_PG_DSN set the
same run uses the PostgreSQL ledger and store, and the second test checks that a restarted gateway
continues the chain.
"""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from typing import Any

import pytest

from harness.generators.g1 import evaluate_finance_invariants
from harness.stack import checks
from harness.stack.local import LocalStack, local_stack, run_invoices
from rippleback.ledger import verify_events

DSN = os.environ.get("RB_TEST_PG_DSN")
INVOICES = 12


def _reset(dsn: str) -> None:
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(
            "TRUNCATE public.events, public.versions, public.reads, public.predicate_reads, "
            "public.documents, public.queue_items CASCADE"
        )
        connection.execute("ALTER SEQUENCE IF EXISTS public.queue_enqueue_seq RESTART")


async def _run(dsn: str | None) -> tuple[LocalStack, list[dict[str, Any]], list[Any]]:
    async with local_stack(dsn=dsn, invoices=INVOICES) as stack:
        results = await run_invoices(stack, INVOICES)
        events = list(stack.gateway.core.ledger.events())
        return stack, results, events


def test_four_agents_run_invoices_through_the_real_gateway() -> None:
    _, results, events = asyncio.run(_run(None))
    assert len(results) == 4 * INVOICES
    assert all(r["status"] in ("matched", "approved", "scheduled", "reconciled") for r in results)
    kinds = Counter(e["kind"] for e in events)
    # Every task was opened and ended by the gateway, and the monitor raised nothing.
    assert kinds["task_start"] == kinds["task_end"] == 4 * INVOICES
    assert kinds["alert"] == 0
    # One bank.payout, one mail and one report per invoice, each logged as an effect_submit.
    assert kinds["effect_submit"] == 3 * INVOICES
    assert verify_events(events).valid


@pytest.mark.skipif(DSN is None, reason="RB_TEST_PG_DSN is not set")
def test_postgres_ledger_survives_a_gateway_restart_and_keeps_the_invariants() -> None:
    assert DSN is not None
    _reset(DSN)
    asyncio.run(_run(DSN))
    first = checks.ledger_state(DSN)
    assert first.chain_valid and checks.alerts(DSN) == []
    assert set(checks.invariants(DSN).values()) == {"pass"}
    assert checks.task_outcomes(DSN)["ok"] == 4 * INVOICES
    # A new gateway process on the same database continues the same chain.
    from rippleback.gateway.app import Gateway
    from rippleback.gateway.config import GatewaySettings
    from rippleback.gateway.wiring import build_from_settings

    gateway: Gateway = build_from_settings(GatewaySettings(pg_dsn=DSN, workload_seed=20261209))
    head = gateway.core.ledger.head
    gateway.core.ledger.close()  # type: ignore[attr-defined]
    assert head is not None and (head.seq, head.hash) == (first.head_seq, first.head_hash)
    results = evaluate_finance_invariants(checks.snapshot(DSN))
    assert {r.status for r in results} == {"pass"}
