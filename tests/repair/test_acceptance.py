"""Acceptance (a): the cascade is fully repaired, the clean set is untouched, the bank shows it, a
second repair does nothing; and the receipt has the shape of the inc_0007 fixture's."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from harness.twin import gateway_twin
from rippleback.repair.cascade import run_cascade
from rippleback.repair.executor import repair
from rippleback.repair.sim import World
from tests.repair.bundles import incident_of, repair_and_bundle

FIXTURE = Path(__file__).resolve().parents[2] / "contracts/fixtures/receipt/receipt_inc_0007.json"


async def fault_free(world: World) -> None:
    await run_cascade(world, faulty_vendor=None)


async def run(
    *, release: bool
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], bool]:
    twin = await gateway_twin(fault_free, run_id="twin")
    async with World.open() as world:
        cascade = await run_cascade(world)
        if release:
            world.clock.advance(120)
            await world.release_due()
        incident = incident_of(world, cascade)
        if release:
            result = await repair(world, incident)
            await world.core.approvals.record(
                incident.incident_id,
                approved_by="operator-1",
                damage_set_hash=result.ctx.damage_set_hash,
            )
        built = await repair_and_bundle(world, incident, twin=twin)
        again = await repair(world, incident)
        statement = world.bank.statement()["entries"]
        repaired = {k: v for k, (_, v) in world.records().items()}
        expected = {k: v for k, (_, v) in twin.records.items()}
        assert repaired == expected  # every record equals the fault-free run
        return built.bundle.receipt, built.bundle.receipt["damage_set"], statement, again.noop


def test_cancelled_payout_cascade_is_fully_repaired() -> None:
    receipt, _, statement, noop = asyncio.run(run(release=False))
    assert receipt["clean_set_merkle"]["root_before"] == receipt["clean_set_merkle"]["root_after"]
    assert receipt["clean_set_merkle"]["leaf_count"] > 0
    assert [e["action"] for e in receipt["effects"]] == ["cancelled"]
    assert statement == []  # the bank never saw the cancelled payout
    assert noop and not receipt["open_items"]
    assert receipt["twin"]["differing_record_keys"] == 0


def test_refunded_payout_cascade_is_fully_repaired() -> None:
    receipt, _, statement, noop = asyncio.run(run(release=True))
    assert receipt["clean_set_merkle"]["root_before"] == receipt["clean_set_merkle"]["root_after"]
    [effect] = receipt["effects"]
    assert effect["action"] == "compensated" and effect["compensating_external_ref"]
    refunds = [e for e in statement if e["entry_type"] == "refund"]
    assert [r["entry_id"] for r in refunds] == [effect["compensating_external_ref"]]
    assert refunds[0]["refund_of"] == effect["external_ref"]
    assert noop and receipt["twin"]["differing_record_keys"] == 0


def test_the_receipt_has_the_shape_of_the_inc_0007_fixture() -> None:
    receipt, damage, _, _ = asyncio.run(run(release=False))
    fixture = json.loads(FIXTURE.read_text("utf-8"))
    kinds = [(m["ref"].split(":", 1)[0], m["rule"]) for m in damage["members"]]
    # The cascade has the same damage chain as the fixture, for the one invoice that is damaged.
    assert kinds == [
        (m["ref"].split(":", 1)[0], m["rule"]) for m in fixture["damage_set"]["members"]
    ]
    for name in (
        "damage_set",
        "restored",
        "rederived",
        "effects_cancelled",
        "effects_compensated",
        "tasks_redone",
        "tasks_cancelled",
        "open_items",
    ):
        assert receipt["counts"][name] == fixture["counts"][name], name
    assert [t["as_of_seq"] is not None for t in receipt["tasks"]] == [True, True]
    assert receipt["soundness"] == fixture["soundness"]


def test_the_stopwatch_and_covering_points_come_from_the_ledger() -> None:
    async def scenario() -> dict[str, Any]:
        async with World.open() as world:
            cascade = await run_cascade(world)
            incident = incident_of(world, cascade)
            world.clock.advance(5)
            alert = await world.raise_alert(
                incident.incident_id, incident.roots, detector="hard_rule.bank_change", detail="d"
            )
            built = await repair_and_bundle(world, incident)
            receipt = built.bundle.receipt
            assert receipt["stopwatch"]["identified"]["seq"] == alert
            assert receipt["roots"][0]["named_by"] == "detector"
            return dict(receipt)

    receipt = asyncio.run(scenario())
    watch = receipt["stopwatch"]
    assert watch["identify_seconds"] > 0 and watch["contain_seconds"] >= watch["identify_seconds"]
    [effect] = receipt["effects"]
    assert effect["covered_at"]["seq"] == watch["fenced"]["seq"]
    assert effect["covering_latency_seconds"] > 0
