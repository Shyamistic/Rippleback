"""Acceptance (b) and (c): the honest bundle passes rb-verify, and any edit to it fails."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from rippleback.repair.cascade import run_cascade
from rippleback.repair.sim import World
from tests.repair.bundles import (
    Built,
    failures,
    incident_of,
    repair_and_bundle,
    verify,
)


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


def expect_pass(report: dict[str, Any]) -> None:
    """Every check passes, except check 8 which is skipped without a twin."""
    assert failures(report) == [], report
    assert report["_exit"] == 0 and report["verdict"] == "pass"


def test_the_honest_bundle_of_a_cancelled_payout_passes_every_check(tmp_path: Path) -> None:
    path, built = asyncio.run(honest(tmp_path))
    _, report = verify(path, built)
    expect_pass(report)
    results = {c["id"]: c["result"] for c in report["checks"]}
    assert [results[i] for i in range(1, 8)] == ["pass"] * 7 and results[8] == "skipped"


def test_the_honest_bundle_of_a_refunded_payout_passes_every_check(tmp_path: Path) -> None:
    path, built = asyncio.run(honest(tmp_path, release=True))
    _, report = verify(path, built)
    expect_pass(report)


def mutate(path: Path, name: str, change: Any) -> Path:
    """Copy the bundle with one file edited. `bundle.json` digests are recomputed so the edit is
    judged by the checks, not by the file-digest gate."""
    import hashlib

    out = path.with_name(f"mutant-{abs(hash(name))}.zip")
    with zipfile.ZipFile(path) as source:
        files = {n: source.read(n) for n in source.namelist()}
    files[name] = change(files[name])
    meta = json.loads(files["bundle.json"])
    for entry in meta["files"]:
        if entry["path"] == name:
            entry["sha256"] = hashlib.sha256(files[name]).hexdigest()
    files["bundle.json"] = json.dumps(meta, indent=2, sort_keys=True).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for n, data in files.items():
            target.writestr(n, data)
    out.write_bytes(buffer.getvalue())
    return out


def test_any_edit_to_the_bundle_makes_rb_verify_fail(tmp_path: Path) -> None:
    """Acceptance (c): flip one thing in each file of an honest bundle; every edit is caught."""
    path, built = asyncio.run(honest(tmp_path))

    def flip_receipt(raw: bytes) -> bytes:
        receipt = json.loads(raw)
        receipt["counts"]["damage_set"] += 1
        return json.dumps(receipt, indent=2, sort_keys=True).encode()

    def drop_line(raw: bytes) -> bytes:
        lines = raw.splitlines(keepends=True)
        # Drop the second line. repaired_after.jsonl has only three lines, so a drop at index 3
        # changed nothing there, and the test passed only because the honest bundle failed.
        return b"".join(lines[:1] + lines[2:])

    def tweak_value(raw: bytes) -> bytes:
        lines = raw.splitlines(keepends=True)
        row = json.loads(lines[-1])
        row["value"] = {"tampered": True} if row["value"] is not None else {"x": 1}
        return b"".join([*lines[:-1], json.dumps(row, sort_keys=True).encode() + b"\n"])

    def drop_invariant(raw: bytes) -> bytes:
        # The definitions file holds no "pass" text, so a text swap there changed nothing.
        definitions = json.loads(raw)
        definitions["invariants"] = definitions["invariants"][1:]
        return json.dumps(definitions, indent=2, sort_keys=True).encode()

    def tweak_checkpoint(raw: bytes) -> bytes:
        # The file holds one checkpoint. Dropping it only downgrades check 1 to a warning.
        row = json.loads(raw.splitlines()[0])
        row["head_hash"] = "0" * 64
        return json.dumps(row, sort_keys=True).encode() + b"\n"

    def swap_account(raw: bytes) -> bytes:
        # The cancelled payout leaves the statement empty, so there is no amount to edit. Add a
        # payout the gateway never submitted.
        statement = json.loads(raw)
        statement["entries"].append(
            {"kind": "payout", "idempotency_key": "never-submitted", "amount_minor": 1}
        )
        return json.dumps(statement, indent=2, sort_keys=True).encode()

    edits = {
        "receipt.json": flip_receipt,
        "events.jsonl": drop_line,
        "state/versions.jsonl": tweak_value,
        "state/clean_after.jsonl": drop_line,
        "state/repaired_after.jsonl": drop_line,
        "bank/statement.json": swap_account,
        "witness/checkpoints.jsonl": tweak_checkpoint,
        "state/invariants.json": drop_invariant,
    }
    for name, change in edits.items():
        mutant = mutate(path, name, change)
        code, report = verify(mutant, built)
        assert code != 0 and report.get("verdict") != "pass", name
