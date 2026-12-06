"""R12: the bundle and its verification follow the incident, not the length of the ledger (D00-74).

Twenty judge-style sessions run one after another in the same world. Each one pads the ledger with
healthy tasks, lets the assistant write a wrong record, repairs it, builds the bundle and checks it
with `rb-verify`. The ledger grows with every session; the bundle's events and the time `rb-verify`
takes must not. Runs on the simulation `World` (real gateway core, in-memory store), with the real
`rb-verify` from verify\\.venv in a child process. Set R12_FULL_LEDGER=1 to rebuild the old
behaviour (the whole ledger in every bundle) and print the same table for comparison.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest

from rippleback.receipt import builder
from rippleback.repair.cascade import _written_version
from rippleback.repair.runtime import Program, Session
from rippleback.repair.sim import World
from tests.repair.bundles import incident_of, repair_and_bundle, verify
from tests.repair.test_bundle_verify import expect_pass
from tests.repair.test_repair_general import misread_note, seed, set_currency, write_quote

SESSIONS = 20
PADDING = 12


def chatter() -> Program:
    async def program(s: Session) -> None:
        await s.call("ws.read", doc_id="memo")
        await s.call("calc.eval", expression="2 + 2")

    return program


class Cascade:
    root: str | None = None


async def sessions(tmp_path: Path) -> list[dict[str, float]]:
    rows: list[dict[str, float]] = []
    async with World.open() as world:
        seed(world)
        for number in range(SESSIONS):
            for _ in range(PADDING):
                await world.run_task("assistant-9", "assistant", chatter())
            first = await world.run_task("assistant-1", "assistant", misread_note(90))
            cascade = Cascade()
            cascade.root = _written_version(world, first.task_id)
            await world.run_task("assistant-2", "assistant", write_quote())
            await world.run_task("assistant-3", "assistant", set_currency())
            incident = incident_of(world, cascade, f"inc_{number:04d}")  # type: ignore[arg-type]
            started = time.perf_counter()
            built = await repair_and_bundle(world, incident)
            built_s = time.perf_counter() - started
            path = built.bundle.write(tmp_path / f"bundle{number}.zip")
            started = time.perf_counter()
            _, report = verify(path, built)
            verify_s = time.perf_counter() - started
            expect_pass(report)
            head = world.ledger.head
            assert head is not None
            rows.append(
                {
                    "session": number + 1,
                    "ledger_events": head.seq,
                    "bundle_events": built.bundle.receipt["chain"]["event_count"],
                    "bundle_kib": path.stat().st_size / 1024,
                    "bundle_s": built_s,
                    "verify_s": verify_s,
                }
            )
    return rows


def test_bundle_and_verify_time_stay_flat_over_twenty_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.environ.get("R12_FULL_LEDGER"):
        monkeypatch.setattr(builder, "window_done", lambda roots: lambda events: False)
    rows = asyncio.run(sessions(tmp_path))
    for row in rows:
        print(
            "session {session:2.0f}  ledger {ledger_events:6.0f}  bundle events "
            "{bundle_events:6.0f}  {bundle_kib:7.1f} KiB  build {bundle_s:5.2f}s  "
            "rb-verify {verify_s:5.2f}s".format(**row)
        )
    if os.environ.get("R12_FULL_LEDGER"):
        return
    first, last = rows[:5], rows[-5:]

    def median(part: list[dict[str, float]], key: str) -> float:
        return sorted(r[key] for r in part)[len(part) // 2]

    assert rows[-1]["ledger_events"] > 5 * rows[0]["ledger_events"], "the ledger did grow"
    assert max(r["bundle_events"] for r in rows) <= 1.5 * max(
        r["bundle_events"] for r in rows[:3]
    ), "the bundle holds the incident, not the ledger"
    assert median(last, "verify_s") <= 1.5 * median(first, "verify_s") + 0.3
