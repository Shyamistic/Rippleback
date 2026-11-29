"""W11/W13 cascade comparison integration points."""

from __future__ import annotations

import json
from pathlib import Path

from baselines.strategies import AgentOnlyUndo, Incident
from tests.baselines.test_b1_b2 import FixtureView

EVENTS = Path(__file__).resolve().parents[2] / "contracts/fixtures/events/incident_inc_0007.json"


def test_agent_only_undo_fails_for_cascade() -> None:
    events = [
        event for event in json.loads(EVENTS.read_text(encoding="utf-8")) if event["seq"] <= 7
    ]
    plan = AgentOnlyUndo().plan(
        Incident("incident_inc_0007", "run", ("t_vm1",), 1, 7, (1, 7)), FixtureView(events)
    )
    # B1 only undoes vendor_master. The payment, ledger entry, and report remain wrong.
    assert len([step for step in plan.steps if step.kind in {"restore", "tombstone"}]) == 1
    assert {"version:v_pmt1", "version:v_led1", "version:v_rep1"}.isdisjoint(plan.touched_refs)


def test_rb_check_passes_for_cascade_after_w08(tmp_path: Path) -> None:
    """W08 supplies the Rippleback bundle and executor: rb-check passes Rippleback's bundle of the
    F05 cascade, run on the real gateway, store and outbox, where B1 leaves the cascade in place."""
    import asyncio

    from harness.check import check_bundle
    from rippleback.repair.cascade import run_cascade
    from rippleback.repair.sim import World
    from tests.repair.bundles import incident_of, repair_and_bundle

    async def scenario() -> tuple[Path, set[str], set[str]]:
        async with World.open() as world:
            cascade = await run_cascade(world)
            assert cascade.fault is not None
            events = [dict(e) for e in world.ledger.events()]
            b1 = AgentOnlyUndo().plan(
                Incident(
                    "inc_0007", "run", (cascade.fault.task_id,), 1, len(events), (1, len(events))
                ),
                FixtureView(events),
            )
            built = await repair_and_bundle(world, incident_of(world, cascade))
            damaged = {m["ref"] for m in built.bundle.receipt["damage_set"]["members"]}
            return built.bundle.write(tmp_path / "rippleback.zip"), set(b1.touched_refs), damaged

    path, b1_touched, damaged = asyncio.run(scenario())
    report = check_bundle(path)
    assert report.verdict == "pass", report.as_dict()
    assert [c.result for c in report.checks[:2]] == ["pass", "pass"]
    assert report.stopwatch["contain_seconds"] is not None
    # B1 undoes the faulty agent's own write and nothing downstream; Rippleback accounts for every
    # damaged payment, ledger entry, task and effect.
    downstream = {ref for ref in damaged if not ref.startswith("version:")}
    assert downstream and b1_touched.isdisjoint(downstream)
    assert len(damaged) > len(b1_touched)
