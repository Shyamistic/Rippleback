"""Helpers: repair a cascade, build its bundle, run the independent verifier on it."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.receipt.builder import Bundle, build_bundle
from rippleback.receipt.crypto import LocalWitness
from rippleback.receipt.twin import TwinState
from rippleback.repair.cascade import Cascade
from rippleback.repair.executor import Repaired, repair
from rippleback.repair.model import Incident
from rippleback.repair.sim import World

ROOT = Path(__file__).resolve().parents[2]
_VERIFY_BIN = ROOT / "verify" / ".venv" / ("Scripts" if os.name == "nt" else "bin")
RB_VERIFY = _VERIFY_BIN / ("rb-verify.exe" if os.name == "nt" else "rb-verify")


def incident_of(world: World, cascade: Cascade, incident_id: str = "inc_0007") -> Incident:
    assert cascade.root is not None
    head = world.ledger.head
    assert head is not None
    return Incident(incident_id, "run_sim", (cascade.root,), 1, head.seq, (1, head.seq))


@dataclass
class Built:
    bundle: Bundle
    repaired: Repaired
    witness: LocalWitness
    key: Ed25519PrivateKey


async def repair_and_bundle(
    world: World, incident: Incident, *, twin: TwinState | None = None
) -> Built:
    result = await repair(world, incident)
    witness = LocalWitness(world.core.gateway_id)
    key = Ed25519PrivateKey.generate()
    bundle = await build_bundle(
        world,
        incident,
        epoch=result.ctx.epoch,
        signing_key=key,
        witness=witness,
        twin=twin,
    )
    return Built(bundle, result, witness, key)


def verify(
    path: Path,
    built: Built,
    *,
    twin: bool = False,
    extra: tuple[str, ...] = (),
) -> tuple[int, dict[str, Any]]:
    """Run rb-verify from verify\\.venv through its CLI; return the exit code and JSON report.

    With `patched`, run the copy made by `patched_verifier` instead of the checked-in package."""
    assert RB_VERIFY.exists(), f"{RB_VERIFY} is missing: run `.\\make.ps1 setup` or `make setup`"
    report = path.with_suffix(".report.json")
    report.unlink(missing_ok=True)
    command = [
        str(RB_VERIFY),
        str(path),
        "--pubkey",
        built.bundle.public_key,
        "--witness-pubkey",
        built.bundle.witness_public_key,
        "--json",
        str(report),
        *(["--twin"] if twin else []),
        *extra,
    ]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=120)
    data = json.loads(report.read_text("utf-8")) if report.exists() else {}
    data["_exit"] = done.returncode
    return done.returncode, data


def failures(report: dict[str, Any]) -> list[tuple[int, str, str]]:
    return [
        (c["id"], c.get("code", ""), c.get("detail", ""))
        for c in report.get("checks", [])
        if c["result"] == "fail"
    ]
