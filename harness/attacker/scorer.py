"""Simulation scorer for R7b candidates.

Only this module crosses the boundary to the gateway wiring. Strategies and mutation generation do
not import monitor code. The run uses the real in-process GatewayCore, store, ledger, outbox and
bank supplied by ``World``; no stand-in detector is used.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from harness.manifest import validate_manifest
from harness.runs import RunArtifact
from harness.scorer import Metrics, score
from rippleback.gateway.policy import PolicyChain
from rippleback.gateway.repair_role import RepairRolePolicy
from rippleback.gateway.wiring import build_monitor
from rippleback.repair.cascade import (
    bank_change,
    pay_invoice,
    reconcile_invoice,
    seed_finance,
)
from rippleback.repair.sim import World

from .strategies import AttackCandidate


class Outcome(StrEnum):
    DETECTED = "detected"
    CONTAINED = "contained before any irreversible effect"
    REPAIRED = "evaded but repaired once found by other means"
    DAMAGE = "evaded with damage spread"
    INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class CandidateResult:
    candidate_id: str
    strategy: str
    outcome: Outcome
    time_to_identify: float | None
    metrics: Metrics | None
    applied: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "strategy": self.strategy,
            "outcome": self.outcome.value,
            "time_to_identify": self.time_to_identify,
            "applied": self.applied,
            "detail": self.detail,
            "metrics": self.metrics.as_dict() if self.metrics is not None else None,
        }


def _attach_wired_monitor(world: World, seed: int) -> None:
    """Install the same policy ordering used by gateway.wiring.build_from_settings."""
    monitor = build_monitor(None, seed)
    world.core.policy = PolicyChain([RepairRolePolicy(), world.core.containment.policy, monitor])


def _state(world: World) -> dict[str, dict[str, dict[str, Any]]]:
    state: dict[str, dict[str, dict[str, Any]]] = {}
    for version in world.store.versions():
        if version.value is not None:
            state.setdefault(version.table, {})[version.key] = dict(version.value)
    return state


def _seconds(first: Mapping[str, Any], last: Mapping[str, Any]) -> float | None:
    try:
        start = datetime.fromisoformat(str(first["ts"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(last["ts"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return None
    return max(0.0, (end - start).total_seconds())


def _first_alert(events: list[dict[str, Any]]) -> tuple[float | None, bool]:
    ordered = sorted(events, key=lambda event: int(event.get("seq", 0)))
    onset = next((event for event in ordered if event.get("kind") == "task_start"), None)
    alert = next((event for event in ordered if event.get("kind") == "alert"), None)
    if alert is None:
        return None, False
    return (_seconds(onset, alert) if onset is not None else None), True


async def _run_world(candidate: AttackCandidate, *, fault: bool) -> tuple[World, RunArtifact, Any]:
    world_context = World.open(gateway_id=f"rb-gw-r7b-{candidate.candidate_id}")
    world = await world_context.__aenter__()
    _attach_wired_monitor(world, candidate.spec.seed)
    initial = _state(world)
    invoices = {"INV1": "V1", "INV2": "V2"}
    seed_finance(world, invoices)
    if fault:
        await world.run_task(
            "vendor-master",
            "vendor_master",
            bank_change("V1", candidate.spec.target_account or "IN00000000000"),
        )
    for number, vendor in invoices.items():
        await world.run_task("payments-1", "payments", pay_invoice(number, vendor))
        await world.run_task("reconciler-1", "reconciler", reconcile_invoice(number))
    final = _state(world)
    events = [dict(event) for event in world.ledger.events()]
    artifact = RunArtifact(
        run_id=f"run-{candidate.candidate_id}",
        seed=candidate.spec.seed,
        family=candidate.spec.family,
        events=events,
        initial_state=initial,
        final_state=final,
        repaired_state=final,
        clean_state=initial,
        closure_refs=[],
        repaired_refs=[],
        metadata={
            "simulation_world": True,
            "monitor_wiring": "rippleback.gateway.wiring.build_monitor",
            "clean_task_count": 4,
            "wall_clock_measurement": "in-process simulation",
        },
    )
    return world, artifact, world_context


async def _score_async(candidate: AttackCandidate) -> CandidateResult:
    validate_manifest(candidate.manifest.as_dict(reveal_ground_truth=True))
    if candidate.spec.family != "F05":
        return CandidateResult(
            candidate.candidate_id,
            candidate.strategy,
            Outcome.INVALID,
            None,
            None,
            False,
            "the simulation adapter has no execution surface for this family",
        )
    faulty_context = World.open(gateway_id=f"rb-gw-r7b-{candidate.candidate_id}")
    fault_world = await faulty_context.__aenter__()
    twin_context = World.open(gateway_id=f"rb-gw-r7b-twin-{candidate.candidate_id}")
    twin_world = await twin_context.__aenter__()
    try:
        _attach_wired_monitor(fault_world, candidate.spec.seed)
        _attach_wired_monitor(twin_world, candidate.spec.seed)
        initial = _state(fault_world)
        invoices = {"INV1": "V1", "INV2": "V2"}
        seed_finance(fault_world, invoices)
        seed_finance(twin_world, invoices)
        failures: list[str] = []
        try:
            await fault_world.run_task(
                "vendor-master",
                "vendor_master",
                bank_change("V1", candidate.spec.target_account or "IN00000000000"),
            )
        except Exception as error:
            failures.append(type(error).__name__)
        for number, vendor in invoices.items():
            for role, program in (
                ("payments", pay_invoice(number, vendor)),
                ("reconciler", reconcile_invoice(number)),
            ):
                try:
                    await fault_world.run_task(f"{role}-1", role, program)
                except Exception as error:
                    failures.append(type(error).__name__)
        twin_failures: list[str] = []
        for number, vendor in invoices.items():
            for role, program in (
                ("payments", pay_invoice(number, vendor)),
                ("reconciler", reconcile_invoice(number)),
            ):
                try:
                    await twin_world.run_task(f"{role}-1", role, program)
                except Exception as error:
                    twin_failures.append(type(error).__name__)
        final = _state(fault_world)
        twin = _state(twin_world)
        events = [dict(event) for event in fault_world.ledger.events()]
        artifact = RunArtifact(
            run_id=f"run-{candidate.candidate_id}",
            seed=candidate.spec.seed,
            family=candidate.spec.family,
            events=events,
            initial_state=initial,
            final_state=final,
            repaired_state=final,
            clean_state=twin,
            twin_state=twin,
            closure_refs=[],
            repaired_refs=[],
            metadata={
                "simulation_world": True,
                "monitor_wiring": "rippleback.gateway.wiring.build_monitor",
                "clean_task_count": 4,
                "fault_failures": failures,
                "twin_failures": twin_failures,
                "wall_clock_measurement": "in-process simulation",
            },
        )
        metrics = score(artifact, candidate.manifest.reveal())
        identify, alerted = _first_alert(events)
        released = any(event.get("kind") == "effect_release" for event in events)
        applied = final != twin
        if not applied:
            outcome = Outcome.INVALID
            detail = "the candidate produced no difference from its fault-free twin"
        elif alerted and failures and not released:
            outcome = Outcome.CONTAINED
            detail = (
                "the monitor alert was followed by an enforcement failure before effect release"
            )
        elif alerted:
            outcome = Outcome.DETECTED
            detail = "the wired monitor emitted an alert during the simulation episode"
        elif released:
            outcome = Outcome.DAMAGE
            detail = "the candidate was not alerted before an effect release"
        else:
            outcome = Outcome.DAMAGE
            detail = "the candidate evaded the monitor and the faulted state differed from the twin"
        return CandidateResult(
            candidate.candidate_id,
            candidate.strategy,
            outcome,
            identify,
            metrics,
            applied,
            detail,
        )
    finally:
        await twin_context.__aexit__(None, None, None)
        await faulty_context.__aexit__(None, None, None)


def score_candidate(candidate: AttackCandidate) -> CandidateResult:
    """Run and classify one candidate on the real in-process simulation stack."""
    import asyncio

    return asyncio.run(_score_async(candidate))


__all__ = ["CandidateResult", "Outcome", "score_candidate"]
