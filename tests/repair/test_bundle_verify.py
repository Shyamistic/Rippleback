"""Acceptance (b) and (c): the honest bundle passes rb-verify, and any edit to it fails."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from rippleback.repair.cascade import run_cascade
from rippleback.repair.sim import World
from tests.repair.bundles import (
    KEY_BUG,
    Built,
    failures,
    incident_of,
    patched_verifier,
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
    """Every check passes, except check 8 which is skipped without a twin. A failure that is only
    the V01 verifier bug (NOTES.md, R1 issue 1) is an expected failure until V01 is corrected."""
    problems = failures(report)
    if problems and all(
        code == "E_IDEMPOTENCY_KEY" and KEY_BUG in why for _, code, why in problems
    ):
        pytest.xfail(
            "V01 redo_originals keyed by 'task:<id>', looked up by bare id; "
            "verifier-only fix pending"
        )
    assert problems == [], report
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


def test_with_the_verifier_key_lookup_corrected_every_check_passes(tmp_path: Path) -> None:
    """The bundle is right: the same bundle passes all seven checks under a copy of the verifier
    that strips `task:` before the lookup. Both payout shapes."""
    patched = patched_verifier(tmp_path / "patched")
    for release in (False, True):
        folder = tmp_path / ("released" if release else "held")
        folder.mkdir()
        path, built = asyncio.run(honest(folder, release=release))
        code, report = verify(path, built, patched=patched)
        assert failures(report) == [] and code == 0, report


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
        return b"".join(lines[:3] + lines[4:])

    def tweak_value(raw: bytes) -> bytes:
        lines = raw.splitlines(keepends=True)
        row = json.loads(lines[-1])
        row["value"] = {"tampered": True} if row["value"] is not None else {"x": 1}
        return b"".join([*lines[:-1], json.dumps(row, sort_keys=True).encode() + b"\n"])

    def swap_account(raw: bytes) -> bytes:
        return raw.replace(b'"amount_minor"', b'"amount_minor_x"', 1)

    edits = {
        "receipt.json": flip_receipt,
        "events.jsonl": drop_line,
        "state/versions.jsonl": tweak_value,
        "state/clean_after.jsonl": drop_line,
        "state/repaired_after.jsonl": drop_line,
        "bank/statement.json": swap_account,
        "witness/checkpoints.jsonl": drop_line,
        "state/invariants.json": lambda raw: raw.replace(b"pass", b"fail"),
    }
    for name, change in edits.items():
        mutant = mutate(path, name, change)
        code, report = verify(mutant, built)
        assert code != 0 and report.get("verdict") != "pass", name
