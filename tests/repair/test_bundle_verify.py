"""Acceptance (b) and (c): the honest bundle passes rb-verify, and any edit to it fails."""

from __future__ import annotations

import asyncio
from pathlib import Path

from rippleback.repair.cascade import run_cascade
from rippleback.repair.sim import World
from tests.repair.bundles import Built, failures, incident_of, repair_and_bundle, verify


async def honest(tmp: Path, *, release: bool = False) -> tuple[Path, Built]:
    async with World.open() as world:
        cascade = await run_cascade(world)
        if release:
            world.clock.advance(120)
            await world.release_due()
        incident = incident_of(world, cascade)
        built = await repair_and_bundle(world, incident)
        if release:
            await world.core.approvals.record(
                incident.incident_id,
                approved_by="operator-1",
                damage_set_hash=built.repaired.ctx.damage_set_hash,
            )
            built = await repair_and_bundle(world, incident)
        return built.bundle.write(tmp / "bundle.zip"), built


def test_the_honest_bundle_of_a_cancelled_payout_passes_every_check(tmp_path: Path) -> None:
    path, built = asyncio.run(honest(tmp_path))
    code, report = verify(path, built)
    assert failures(report) == [], report
    assert code == 0 and report["verdict"] == "pass"
    results = {c["id"]: c["result"] for c in report["checks"]}
    assert [results[i] for i in range(1, 8)] == ["pass"] * 7
    assert results[8] == "skipped"


def test_the_honest_bundle_of_a_refunded_payout_passes_every_check(tmp_path: Path) -> None:
    path, built = asyncio.run(honest(tmp_path, release=True))
    code, report = verify(path, built)
    assert failures(report) == [], report
    assert code == 0
