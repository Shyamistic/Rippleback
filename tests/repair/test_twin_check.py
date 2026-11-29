"""Check 8: the repaired state equals the twin, exactly, with the twin run on the real gateway."""

from __future__ import annotations

import asyncio
from pathlib import Path

from harness.twin import gateway_twin
from rippleback.repair.cascade import run_cascade
from rippleback.repair.sim import World
from tests.repair.bundles import (
    failures,
    incident_of,
    patched_verifier,
    repair_and_bundle,
    verify,
)


async def scenario(tmp: Path, *, break_twin: bool) -> tuple[Path, object]:
    async def fault_free(world: World) -> None:
        await run_cascade(world, faulty_vendor=None)

    twin = await gateway_twin(fault_free, run_id="run_sim_twin")
    if break_twin:
        key = "payment:PMT-INV1"
        table, value = twin.records[key]
        records = {**twin.records, key: (table, {**value, "amount_minor": 1})}
        twin = type(twin)(twin.run_id, twin.seed, records)
    async with World.open() as world:
        cascade = await run_cascade(world)
        built = await repair_and_bundle(world, incident_of(world, cascade), twin=twin)
        return built.bundle.write(tmp / "bundle.zip"), built


def test_the_repaired_cascade_equals_its_twin_on_every_record(tmp_path: Path) -> None:
    path, built = asyncio.run(scenario(tmp_path, break_twin=False))
    patched = patched_verifier(tmp_path / "patched")
    code, report = verify(path, built, twin=True, patched=patched)  # type: ignore[arg-type]
    assert failures(report) == [] and code == 0, report
    check8 = next(c for c in report["checks"] if c["id"] == 8)
    assert check8["result"] == "pass", check8
    receipt = built.bundle.receipt  # type: ignore[attr-defined]
    assert receipt["twin"]["differing_record_keys"] == 0
    assert receipt["twin"]["agreeing_record_keys"] > 5


def test_a_twin_that_differs_on_one_record_fails_check_8(tmp_path: Path) -> None:
    path, built = asyncio.run(scenario(tmp_path, break_twin=True))
    patched = patched_verifier(tmp_path / "patched")
    code, report = verify(path, built, twin=True, patched=patched)  # type: ignore[arg-type]
    assert code != 0
    assert [f[1] for f in failures(report)] == ["E_TWIN_MISMATCH"]
