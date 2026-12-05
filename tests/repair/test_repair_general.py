"""The kill switch over a general task: a wrong record written by the assistant is repaired.
The assistant misreads a note and writes a wrong tax rate into a workspace record; a second task
reads that record and writes a quote from it; a third task writes an unrelated record. The monitor
names the first task's write as the root, the repair restores the record, redoes the quote and
leaves the unrelated record alone, and the receipt passes `rb-verify`. This runs on the simulation
`World` (real gateway core, in-memory store, workspace tools served by the store server), not on
the Docker stack.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from rippleback.repair.cascade import _written_version
from rippleback.repair.runtime import Program, Session
from rippleback.repair.sim import World
from tests.repair.bundles import incident_of, repair_and_bundle, verify
from tests.repair.test_bundle_verify import expect_pass

RATE_KEY = "workspace_record:settings.tax"


def seed(world: World) -> None:
    world.seed(
        "workspace_record",
        RATE_KEY,
        {
            "record_id": "settings.tax",
            "collection": "settings",
            "id": "tax",
            "fields": {"rate": 18},
        },
    )
    world.seed(
        "workspace_doc",
        "workspace_doc:memo",
        {
            "doc_id": "memo",
            "kind": "note",
            "title": "Memo",
            "body": "Tax is 18 percent.",
            "revision": 1,
        },
    )


def misread_note(rate: int) -> Program:
    async def program(s: Session) -> None:
        await s.call("ws.read", doc_id="memo")
        await s.call("rec.put", collection="settings", id="tax", fields={"rate": rate})

    return program


def write_quote() -> Program:
    async def program(s: Session) -> None:
        got = await s.call("rec.get", collection="settings", id="tax")
        rate = got.data["record"]["fields"]["rate"]
        calc = await s.call("calc.eval", expression=f"1000 * {rate} / 100")
        await s.call(
            "ws.create", title="Quote", body=f"Tax is {calc.data['result']}", doc_id="quote"
        )

    return program


def set_currency() -> Program:
    async def program(s: Session) -> None:
        await s.call("rec.put", collection="settings", id="currency", fields={"code": "INR"})

    return program


async def run(world: World, *, fault: bool) -> str | None:
    seed(world)
    root = None
    if fault:
        first = await world.run_task("assistant-1", "assistant", misread_note(90))
        root = _written_version(world, first.task_id)
    await world.run_task("assistant-2", "assistant", write_quote())
    await world.run_task("assistant-3", "assistant", set_currency())
    return root


def values(world: World) -> dict[str, Any]:
    return {k: v for k, v in world.state().items() if not k.startswith("memory:")}


def test_a_wrong_workspace_record_is_repaired_to_the_fault_free_state(tmp_path: Path) -> None:
    async def scenario() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], Any]:
        async with World.open() as twin:
            await run(twin, fault=False)
            fault_free = values(twin)
        async with World.open() as world:
            root = await run(world, fault=True)
            assert root is not None
            wrong = values(world)

            class Cascade:  # the incident helper only needs the root version
                pass

            cascade = Cascade()
            cascade.root = root  # type: ignore[attr-defined]
            incident = incident_of(world, cascade)  # type: ignore[arg-type]
            built = await repair_and_bundle(world, incident)
            path = built.bundle.write(tmp_path / "bundle.zip")
            return fault_free, wrong, values(world), (built, path)

    fault_free, wrong, repaired, (built, path) = asyncio.run(scenario())
    assert wrong[RATE_KEY]["fields"]["rate"] == 90
    assert wrong["workspace_doc:quote"]["body"] == "Tax is 900"
    assert repaired == fault_free, "the repaired state equals the fault-free twin"
    assert repaired[RATE_KEY]["fields"]["rate"] == 18
    assert repaired["workspace_doc:quote"]["body"] == "Tax is 180"
    kinds = [step[0] for step in built.repaired.ctx.steps]
    assert kinds.count("redo_task") == 1, "only the quote task is redone"
    _, report = verify(path, built)
    expect_pass(report)
