"""Forks of the real stack's state: the fault-free twin, and the baselines B1 and B2.

A fork is a copy of the stack's PostgreSQL database (`pg_dump` into a new database) and of the
effect server's outbox file, served in this process by `harness.stack.local` (the same gateway,
store and effect server code the containers run, over loopback HTTP, with the agents in this
process). Forks let one state be repaired, or replayed, more than once:

- the twin: the fork taken before the fault, then the same tasks run without the fault
  (bundle.md section 7.3). It is run twice, and the two runs are compared to measure how often a
  fault-free run disagrees with itself;
- B1 (agent-only undo) and B2 (snapshot restore) on forks of the state after the fault, each
  scored against the twin: the wrong records it leaves.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from agents.runtime.gateway_tasks import TaskRuntime
from agents.worker import AGENTS
from harness.stack import checks
from harness.stack.compose import Stack, run
from harness.stack.local import LocalStack, local_stack
from rippleback.receipt.crypto import sha256_jcs
from rippleback.receipt.twin import TwinState

WORLD_ASSIGNED = ("effect_id", "external_ref")
"""Fields the world assigns (an effect server's id, a bank reference): no agent computes them."""


def fork_dsn(stack: Stack, name: str) -> str:
    return stack.dsn.rsplit("/", 1)[0] + f"/{name}"


def snapshot(stack: Stack, name: str, outbox_to: Path) -> str:
    """Copy the database and the outbox as they are now; return the fork's DSN."""
    dump = run(
        ["docker", "exec", stack.container("postgres"), "pg_dump", "-U", "rippleback",
         "-d", "rippleback", "--no-owner"],
        timeout=600,
    ).stdout  # fmt: skip
    base = ["docker", "exec", "-i", stack.container("postgres"), "psql", "-U", "rippleback", "-q"]
    run([*base, "-d", "postgres", "-c", f"DROP DATABASE IF EXISTS {name}"])
    run([*base, "-d", "postgres", "-c", f"CREATE DATABASE {name}"])
    run([*base, "-d", name, "-v", "ON_ERROR_STOP=1"], stdin=dump, timeout=600)
    outbox_to.parent.mkdir(parents=True, exist_ok=True)
    run(
        ["docker", "cp", f"{stack.service_container('effects')}:/var/lib/rippleback/outbox.sqlite",
         str(outbox_to)],
    )  # fmt: skip
    return fork_dsn(stack, name)


def drop(stack: Stack, name: str) -> None:
    base = ["docker", "exec", stack.container("postgres"), "psql", "-U", "rippleback", "-d"]
    run([*base, "postgres", "-c", f"DROP DATABASE IF EXISTS {name}"], check=False)


def records(dsn: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """The live, non-deleted records of a database: key to (table, value)."""
    return {
        key: (table, value)
        for table, by_key in checks.snapshot(dsn).items()
        for key, value in by_key.items()
    }


def compare_fields(state: dict[str, tuple[str, dict[str, Any]]]) -> dict[str, list[str]]:
    """For each table whose records carry a world-assigned field, the fields an agent computes."""
    fields: dict[str, set[str]] = {}
    assigned: set[str] = set()
    for table, value in state.values():
        fields.setdefault(table, set()).update(value)
        if any(name in value for name in WORLD_ASSIGNED):
            assigned.add(table)
    return {t: sorted(fields[t] - set(WORLD_ASSIGNED)) for t in sorted(assigned)}


def project(
    state: dict[str, tuple[str, dict[str, Any]]], fields: dict[str, list[str]]
) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, (table, value) in state.items():
        keep = fields.get(table)
        out[key] = sha256_jcs({k: value.get(k) for k in keep} if keep else value)
    return out


def differing(
    left: dict[str, tuple[str, dict[str, Any]]],
    right: dict[str, tuple[str, dict[str, Any]]],
    fields: dict[str, list[str]],
) -> list[str]:
    a, b = project(left, fields), project(right, fields)
    return sorted(key for key in {*a, *b} if a.get(key) != b.get(key))


async def run_episode(
    stack: LocalStack, plan: list[tuple[str, tuple[str, ...]]]
) -> list[dict[str, Any]]:
    """Run a list of (label, roles) through the agents in this process, in order."""
    runtimes = {
        role: (TaskRuntime(stack.agent_url, role, role, stack.agent_token(role, role)), cls())
        for role, cls in AGENTS.items()
    }
    results: list[dict[str, Any]] = []
    for label, roles in plan:
        for role in roles:
            runtime, agent = runtimes[role]
            try:
                await runtime.run(agent)
                results.append({"label": label, "role": role, "ok": True})
            except Exception as error:  # a refused task is a result, as in the real run
                results.append(
                    {"label": label, "role": role, "ok": False, "error": str(error)[:80]}
                )
    return results


async def twin_run(
    dsn: str, outbox: Path, plan: list[tuple[str, tuple[str, ...]]], *, seed: int, invoices: int
) -> dict[str, tuple[str, dict[str, Any]]]:
    """The fault-free run of the same tasks on a fork, and its final records."""
    async with local_stack(
        dsn=dsn, seed=seed, invoices=invoices, seed_data=False, outbox_db=str(outbox)
    ) as local:
        results = await run_episode(local, plan)
        failed = [r for r in results if not r["ok"]]
        if failed:
            raise RuntimeError(f"the fault-free twin failed {len(failed)} task(s): {failed[:2]}")
    return records(dsn)


def build_twin(
    first: dict[str, tuple[str, dict[str, Any]]],
    second: dict[str, tuple[str, dict[str, Any]]],
    *,
    run_id: str,
    seed: int,
) -> tuple[TwinState, dict[str, Any]]:
    """The twin state from the first replicate, with `self_disagreement` from the pair."""
    fields = compare_fields(first)
    differences = differing(first, second, fields)
    compared = len({*first, *second})
    p = Decimal(len(differences)) / Decimal(compared) if compared else Decimal(0)
    state = TwinState(
        run_id,
        seed,
        first,
        comparison="distributional",
        compare_fields=fields,
        self_disagreement=format(p.normalize(), "f") if differences else "0",
        self_disagreement_pairs=compared,
        llm_replay_cache=True,
    )
    return state, {
        "replicates": 2,
        "records_compared": compared,
        "disagreeing_records": differences,
        "self_disagreement": state.self_disagreement,
        "compare_fields": fields,
    }


def publish(dsn: str, twin: TwinState) -> None:
    """Put the twin where the gateway reads it when it builds a receipt (`rb_twin`)."""
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS public.rb_twin (name TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO public.rb_twin VALUES ('current', %s) "
            "ON CONFLICT (name) DO UPDATE SET value = EXCLUDED.value",
            (twin.to_json(),),
        )


async def baseline(
    dsn: str,
    outbox: Path,
    *,
    mode: str,
    agent: str,
    twin: TwinState,
    seed: int,
    invoices: int,
) -> dict[str, Any]:
    """B1 (`agent_only`) or B2 (`snapshot`) on a fork of the state after the fault, and the
    records it leaves that the fault-free twin does not have."""
    publish(dsn, twin)
    async with local_stack(
        dsn=dsn, seed=seed, invoices=invoices, seed_data=False, outbox_db=str(outbox), repair=True
    ) as local:
        service = local.gateway.control_api.repair
        assert service is not None
        job = await service.rollback_agent(agent, mode=mode)  # type: ignore[arg-type]
        assert job.task is not None
        await asyncio.wait_for(job.task, 300)
        if job.status == "error":
            raise RuntimeError(f"{mode} failed: {job.error}")
        counts = job.result["counts"] if job.result else {}
    wrong = differing(records(dsn), dict(twin.records), dict(twin.compare_fields))
    return {
        "strategy": "B1 agent-only undo" if mode == "agent_only" else "B2 snapshot restore",
        "ran_on": "a fork of the PostgreSQL state after the fault, served in process",
        "steps": counts,
        "wrong_records": len(wrong),
        "wrong_record_keys": wrong[:12],
    }


__all__ = ["baseline", "build_twin", "differing", "publish", "records", "snapshot", "twin_run"]
