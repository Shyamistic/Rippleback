"""R5b, D00-73: a task the redo path cannot re-run is `not_redone`, and the repair finishes.

The simulation World stands in for the gateway; the scheduler is a stand-in for the container
redo that records one task as not redone with a reason and redoes the others. The receipt must
pass rb-verify, list the task with its reason, and still restore, cancel and compensate.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from rippleback.repair.cascade import (
    EVIL_ACCOUNT,
    Cascade,
    bank_change,
    pay_invoice,
    reconcile_invoice,
    seed_finance,
)
from rippleback.repair.containers import cannot_rerun_reason, not_redone, task_kind
from rippleback.repair.journal import no_program
from rippleback.repair.model import RedoOutcome, RedoSpec, task_id_of
from rippleback.repair.redo import RedoScheduler
from rippleback.repair.runtime import CallRecord, Reply, TaskRun
from rippleback.repair.sim import World
from tests.repair.bundles import Built, failures, incident_of, repair_and_bundle, verify
from tests.repair.test_implicit_repair import edit_receipt


class SkippingScheduler(RedoScheduler):
    """Records every reconciler task as not redone, as the container redo does for a task it
    cannot re-run, and redoes the rest."""

    async def run(self) -> tuple[RedoOutcome, ...]:
        keep: list[RedoSpec] = []
        for spec in self.specs:
            original = self.ctx.world.book.get(task_id_of(spec.task))
            if original.role == "reconciler":
                await self.ctx.not_redone_task(
                    spec.task, not_redone(spec.task, "test: the redo cannot run this task")
                )
            else:
                keep.append(spec)
        self.specs = keep
        return await super().run()


class SkippingWorld(World):
    """The World whose repair serves its redo through the scheduler above."""

    def redo_scheduler(self, ctx: Any, specs: Any) -> RedoScheduler:
        return SkippingScheduler(ctx, specs)


async def scenario(tmp: Path) -> tuple[Path, Built]:
    async with SkippingWorld.open() as world:
        seed_finance(world, {"INV1": "V1", "INV2": "V2"})
        fault = await world.run_task(
            "vendor-master", "vendor_master", bank_change("V1", EVIL_ACCOUNT)
        )
        written = next(
            e["payload"]["version"]
            for e in world.ledger.events()
            if e["kind"] == "write" and e["task_id"] == fault.task_id
        )
        await world.run_task("payments-1", "payments", pay_invoice("INV1", "V1"))
        world.clock.advance(1)
        await world.run_task("reconciler-2", "reconciler", reconcile_invoice("INV1"))
        await world.run_task("payments-2", "payments", pay_invoice("INV2", "V2"))
        await world.run_task("reconciler-1", "reconciler", reconcile_invoice("INV2"))
        cascade = Cascade(world, fault, str(written), invoices={"INV1": "V1", "INV2": "V2"})
        built = await repair_and_bundle(world, incident_of(world, cascade))
        return built.bundle.write(tmp / "bundle.zip"), built


def test_a_task_the_redo_cannot_run_is_listed_with_its_reason_and_the_repair_finishes(
    tmp_path: Path,
) -> None:
    path, built = asyncio.run(scenario(tmp_path))
    receipt = built.bundle.receipt
    skipped = [t for t in receipt["tasks"] if t["disposition"] == "not_redone"]
    assert skipped, "no task was recorded as not redone"
    for entry in skipped:
        assert entry["redo_task"] is None and entry["as_of_seq"] is None
        assert entry["note"].startswith("not redone: ") and "test:" in entry["note"]
    assert receipt["counts"]["tasks_not_redone"] == len(skipped)
    assert [t for t in receipt["tasks"] if t["disposition"] == "redone"], "the others were redone"
    assert [e for e in receipt["effects"] if e["action"] in ("cancelled", "compensated")]
    _, report = verify(path, built)
    assert failures(report) == [], report
    assert report["verdict"] == "pass"


def test_rb_verify_rejects_a_not_redone_task_without_a_reason(tmp_path: Path) -> None:
    path, built = asyncio.run(scenario(tmp_path))

    def drop_reason(receipt: dict[str, Any]) -> None:
        for task in receipt["tasks"]:
            if task["disposition"] == "not_redone":
                task["note"] = "skipped"

    _, report = verify(edit_receipt(path, drop_reason), built)
    assert (5, "E_IMPLICIT_TASK") in [(i, code) for i, code, _ in failures(report)]


def _run(role: str, *tools: str) -> TaskRun:
    calls = [CallRecord(tool, {}, Reply(True, {}, None), 1, 1) for tool in tools]
    return TaskRun("task-1", role, role, no_program, calls=calls)


@pytest.mark.parametrize(
    ("role", "tools", "kind"),
    [
        ("approver", ("queue.claim", "store.get"), "queue"),
        ("approver", ("memory.get", "store.get"), "step"),
        ("orchestrator", ("memory.put",), "orchestrator"),
        ("assistant", ("store.get",), "assistant"),
        ("matcher", (), "unknown"),
        ("matcher", ("store.get",), "unknown"),
    ],
)
def test_the_kind_of_a_task_follows_its_role_and_its_first_call(
    role: str, tools: tuple[str, ...], kind: str
) -> None:
    run = _run(role, *tools)
    assert task_kind(run) == kind
    if kind != "queue":
        assert cannot_rerun_reason(kind, run)
