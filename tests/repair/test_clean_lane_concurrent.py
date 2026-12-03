"""Concurrent keys (bundle.md section 4, decision D00-62), built by the receipt builder and checked
by `rb-verify` from verify\\.venv, which never imports rippleback.

A clean lane writes records while the repair runs. Those keys are listed in
`clean_set_merkle.concurrent_keys` and left out of both clean sets; the verifier derives the same
list from the bundle. Hiding a clean key, or listing a damaged one, fails check 4.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from rippleback.repair.cascade import run_cascade
from rippleback.repair.runtime import Session
from rippleback.repair.sim import World
from tests.repair.bundles import Built, failures, incident_of, repair_and_bundle, verify
from tests.repair.test_bundle_verify import mutate


async def lane(world: World) -> None:
    async def writer(s: Session) -> None:
        for n in range(5):
            made = await s.call(
                "store.create",
                table="invoice",
                value={"invoice_number": f"CL-{n}", "vendor_id": "V2", "status": "new"},
            )
            assert made.ok
            await asyncio.sleep(0)

    await world.run_task("clean-lane", "clean", writer)


async def concurrent_bundle(tmp: Path) -> tuple[Path, Built]:
    async with World.open() as world:
        cascade = await run_cascade(world)
        incident = incident_of(world, cascade)
        # The fence goes up first; the clean lane then writes five records while repair runs.
        await world.core.containment.install_fence(incident.incident_id, incident.roots)
        await lane(world)
        built = await repair_and_bundle(world, incident)
        return built.bundle.write(tmp / "bundle.zip"), built


def test_records_a_clean_lane_wrote_during_repair_are_listed_and_the_bundle_verifies(
    tmp_path: Path,
) -> None:
    path, built = asyncio.run(concurrent_bundle(tmp_path))
    receipt = built.bundle.receipt
    listed = receipt["clean_set_merkle"]["concurrent_keys"]
    assert listed == sorted(f"invoice:CL-{n}" for n in range(5))
    kept = {
        json.loads(line)["record_key"]
        for line in built.bundle.files["state/clean_after.jsonl"].decode().splitlines()
    }
    assert kept.isdisjoint(listed)
    _, report = verify(path, built)
    assert failures(report) == [], report


def test_a_receipt_that_hides_a_clean_key_or_lists_a_real_one_fails_check_4(
    tmp_path: Path,
) -> None:
    path, built = asyncio.run(concurrent_bundle(tmp_path))

    def drop_listed(raw: bytes) -> bytes:
        data = json.loads(raw)
        data["clean_set_merkle"]["concurrent_keys"] = data["clean_set_merkle"]["concurrent_keys"][
            1:
        ]
        return json.dumps(data).encode()

    def list_a_clean_key(raw: bytes) -> bytes:
        data = json.loads(raw)
        data["clean_set_merkle"]["concurrent_keys"].append("invoice:INV2")
        return json.dumps(data).encode()

    for change in (drop_listed, list_a_clean_key):
        edited = mutate(path, "receipt.json", change)
        _, report = verify(edited, built)
        check_4 = next(c for c in report["checks"] if c["id"] == 4)
        assert check_4["result"] == "fail", report
        assert check_4["code"] == "E_CLEAN_SET_CHANGED", check_4
