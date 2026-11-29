"""Deterministic fault-free twin execution and counterfactual differences."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from agents._fakes import FakeGateway, FakeGatewayServer
from agents.runtime import FinanceRunResult, GatewayConnection, run_finance_workload
from harness.generators.g1 import G1Workload, generate
from harness.runs import RunArtifact, state_leaves
from rippleback.receipt.twin import TwinState
from rippleback.repair.sim import World


@dataclass(frozen=True)
class TwinRun:
    """The final evidence produced by a fault-free replay."""

    run_id: str
    seed: int
    final_state: dict[str, dict[str, dict[str, Any]]]
    events: list[dict[str, Any]]
    effects: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    manifest: dict[str, Any]
    twin_state: list[dict[str, str]]
    compare_fields: dict[str, list[str]]
    self_disagreement: list[dict[str, Any]]
    difference: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "seed": self.seed,
            "final_state": self.final_state,
            "events": self.events,
            "effects": self.effects,
            "tasks": self.tasks,
            "manifest": self.manifest,
            "twin_state": self.twin_state,
            "compare_fields": self.compare_fields,
            "self_disagreement": self.self_disagreement,
            "difference": self.difference,
        }


def _record_map(state: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> dict[str, dict[str, Any]]:
    return {
        (key if ":" in key else f"{table}:{key}"): dict(value)
        for table, records in state.items()
        for key, value in records.items()
    }


def _effect_ref(entry: Mapping[str, Any]) -> str | None:
    kind = entry.get("kind")
    key = entry.get("idempotency_key")
    if not isinstance(kind, str) or not isinstance(key, str):
        return None
    if "invoice:INV" not in key:
        return f"{kind}#{key}" if kind else None
    suffix = key.split("invoice:INV", 1)[1].split("#", 1)[0]
    return f"{kind}#invoice_{int(suffix)}"


def _entry_map(entries: list[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for entry in entries:
        ref = _effect_ref(entry) if kind == "effect" else (entry.get("ref") or entry.get("name"))
        if isinstance(ref, str):
            result[f"{kind}:{ref}"] = dict(entry)
    return result


def compute_twin_difference(faulty: RunArtifact, twin: TwinRun) -> list[dict[str, Any]]:
    """Return sorted record and effect leaves whose final values differ."""
    differences: list[dict[str, Any]] = []
    faulty_records = _record_map(faulty.final_state)
    twin_records = _record_map(twin.final_state)
    for ref in sorted(set(faulty_records) | set(twin_records)):
        if faulty_records.get(ref) != twin_records.get(ref):
            differences.append(
                {
                    "kind": "record",
                    "name": ref,
                    "faulty": faulty_records.get(ref),
                    "twin": twin_records.get(ref),
                }
            )
    faulty_effects = _entry_map(faulty.effects, "effect")
    twin_effects = _entry_map(twin.effects, "effect")
    for ref in sorted(set(faulty_effects) | set(twin_effects)):
        if faulty_effects.get(ref) != twin_effects.get(ref):
            differences.append(
                {
                    "kind": "effect",
                    "name": ref.split(":", 1)[1] if ref.startswith("effect:") else ref,
                    "faulty": faulty_effects.get(ref),
                    "twin": twin_effects.get(ref),
                }
            )
    return sorted(differences, key=lambda item: (str(item["kind"]), str(item["name"])))


def _execute(
    workload: G1Workload,
) -> tuple[FakeGateway, list[dict[str, Any]], list[dict[str, Any]]]:
    gateway = FakeGateway()
    gateway.seed_workload(workload)
    server = FakeGatewayServer(gateway)

    async def execute() -> FinanceRunResult:
        async with server.running() as url:
            return await run_finance_workload(
                workload, GatewayConnection(url=url, bearer_token=server.token)
            )

    result = asyncio.run(execute())
    events = [
        {"seq": call.seq, "tool": call.name, "arguments": dict(call.arguments)}
        for call in gateway.call_log
    ]
    tasks = [
        {"ref": f"task:{execution.task_id}", "role": execution.role}
        for execution in result.executions
    ]
    return gateway, events, tasks


def twin(run: object) -> TwinRun:
    """Re-run the labelled workload with its injected fault removed."""
    faulty_candidate = getattr(run, "run", run)
    if not isinstance(faulty_candidate, RunArtifact):
        raise TypeError("twin requires a RunArtifact or LabelledRun")
    faulty = faulty_candidate
    config = faulty.metadata.get("workload") or {}
    if not isinstance(config, Mapping):
        config = {}
    workload = generate(
        faulty.seed,
        invoices=int(config.get("invoices", 4)),
        vendors=int(config.get("vendors", 2)),
        shared_reference_fanout=int(config.get("shared_reference_fanout", 2)),
        clean_lane=True,
    )
    gateway, events, tasks = _execute(workload)
    twin_run = TwinRun(
        run_id=f"{faulty.run_id}_twin",
        seed=faulty.seed,
        final_state=gateway.snapshot(),
        events=events,
        effects=list(gateway.effects().values()),
        tasks=tasks,
        manifest={
            "schema_version": 1,
            "twin_run_id": f"{faulty.run_id}_twin",
            "seed": faulty.seed,
            "comparison": "exact",
            "llm_replay_cache": False,
            "twin_state_path": "twin/twin_state.jsonl",
            "compare_fields": {
                table: sorted({field for value in records.values() for field in value})
                for table, records in gateway.snapshot().items()
            },
            "self_disagreement": [],
        },
        twin_state=state_leaves(gateway.snapshot()),
        compare_fields={
            table: sorted({field for value in records.values() for field in value})
            for table, records in gateway.snapshot().items()
        },
        self_disagreement=[],
        difference=[],
    )
    return TwinRun(**{**twin_run.__dict__, "difference": compute_twin_difference(faulty, twin_run)})


async def gateway_twin(
    build: Callable[[World], Awaitable[object]], *, run_id: str, seed: int = 0
) -> TwinState:
    """Run the fault-free scenario on the real gateway, store and outbox, and keep its final state.

    uild runs the same scripted agents as the faulty run, without the fault, on a fresh
    World (rippleback.repair.sim). The twin is then the records present at the end, which the
    bundle carries in 	win/ for check 8 (bundle.md section 7.3).
    """
    async with World.open() as world:
        await build(world)
        return TwinState(run_id, seed, world.records())


__all__ = ["TwinRun", "compute_twin_difference", "gateway_twin", "twin"]
