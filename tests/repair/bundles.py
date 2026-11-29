"""Helpers: repair a cascade, build its bundle, run the independent verifier on it."""

from __future__ import annotations

import json
import os
import shutil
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
VERIFY_PYTHON = ROOT / "verify" / ".venv" / "Scripts" / "python.exe"
RB_VERIFY = ROOT / "verify" / ".venv" / "Scripts" / "rb-verify.exe"
KEY_BUG = "redo task has no original task"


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


def patched_verifier(directory: Path) -> Path:
    """A copy of verify/rb_verify with the one-line key fix V01 missed (NOTES.md, R1).

    V01 keys `redo_originals` by the `task_start` payload `task`, which is a task reference
    (`task:<id>`), and looks it up by the bare task id. The copy strips the prefix. The checked-in
    verify/ is not edited.
    """
    target = directory / "rb_verify"
    shutil.copytree(
        ROOT / "verify" / "rb_verify", target, ignore=shutil.ignore_patterns("__pycache__")
    )
    source = target / "verifier.py"
    text = source.read_text("utf-8")
    old = 'redo_originals[task] = redo_of.removeprefix("task:")'
    assert old in text
    new = 'redo_originals[task.removeprefix("task:")] = redo_of.removeprefix("task:")'
    source.write_text(text.replace(old, new), "utf-8")
    return directory


def verify(
    path: Path,
    built: Built,
    *,
    twin: bool = False,
    extra: tuple[str, ...] = (),
    patched: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run rb-verify from verify\\.venv through its CLI; return the exit code and JSON report.

    With `patched`, run the copy made by `patched_verifier` instead of the checked-in package."""
    report = path.with_suffix(".report.json")
    report.unlink(missing_ok=True)
    launcher = (
        [str(VERIFY_PYTHON), "-c", "import sys; from rb_verify.cli import main; sys.exit(main())"]
        if patched is not None
        else [str(RB_VERIFY)]
    )
    command = [
        *launcher,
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
    env = {**os.environ, **({"PYTHONPATH": str(patched)} if patched is not None else {})}
    done = subprocess.run(
        command, capture_output=True, text=True, check=False, timeout=120, env=env
    )
    data = json.loads(report.read_text("utf-8")) if report.exists() else {}
    data["_exit"] = done.returncode
    return done.returncode, data


def failures(report: dict[str, Any]) -> list[tuple[int, str, str]]:
    return [
        (c["id"], c.get("code", ""), c.get("detail", ""))
        for c in report.get("checks", [])
        if c["result"] == "fail"
    ]
