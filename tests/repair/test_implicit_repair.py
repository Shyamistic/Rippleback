"""R7a: repair of an implicit task (an external application's), end to end in the simulation World.

The vendor-master fault poisons a bank account; the application (one implicit task, opened by the
gateway for its credential) pays from it. Repair restores or compensates the application's tainted
outputs, does not redo its task, and the receipt passes rb-verify under the amended contract
(`contracts/bundle.md` sections 7.1 and 7.4). Runs on the simulation World, not the real stack.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path
from typing import Any

from rippleback.repair.cascade import (
    EVIL_ACCOUNT,
    Cascade,
    bank_change,
    pay_invoice,
    reconcile_invoice,
    seed_finance,
)
from rippleback.repair.runtime import Reply
from rippleback.repair.sim import World
from tests.repair.bundles import Built, failures, incident_of, repair_and_bundle, verify
from tests.repair.test_bundle_verify import mutate


class AppSession:
    """The external application's tool handle: only a credential and calls, no task endpoints."""

    def __init__(self, world: World, identity: Any, task_id: str) -> None:
        self._world, self._identity, self.task_id = world, identity, task_id

    async def call(self, tool: str, **arguments: Any) -> Reply:
        core = self._world.core
        result = await core.call_tool(
            self._identity, tool, arguments, protocol_version="2026-07-28"
        )
        return Reply.of(result)


async def scenario(tmp: Path) -> tuple[Path, Built, str]:
    async with World.open() as world:
        seed_finance(world, {"INV1": "V1", "INV2": "V2"})
        fault = await world.run_task(
            "vendor-master", "vendor_master", bank_change("V1", EVIL_ACCOUNT)
        )
        written = next(
            e["payload"]["version"]
            for e in world.ledger.events()
            if e["kind"] == "write" and e["task_id"] == fault.task_id
        )
        # the application: it holds one implicit credential and never starts or ends a task
        issued = world.core.issue_agent_token("ext-app", "external_app", implicit=True)
        identity = world.core.tokens.verify(issued.token, declared_agent="ext-app")
        opened = await world.core.implicit.open_for(identity)
        assert not hasattr(opened, "is_error")
        session = AppSession(world, identity, opened.task_id)  # type: ignore[union-attr]
        await pay_invoice("INV1", "V1")(session)  # type: ignore[arg-type]
        world.clock.advance(1)
        # a task that reads the application's payment: its input is tombstoned by repair
        await world.run_task("reconciler-2", "reconciler", reconcile_invoice("INV1"))
        # a clean lane the repair must leave alone
        await world.run_task("payments-1", "payments", pay_invoice("INV2", "V2"))
        await world.run_task("reconciler-1", "reconciler", reconcile_invoice("INV2"))
        cascade = Cascade(world, fault, str(written), invoices={"INV1": "V1", "INV2": "V2"})
        built = await repair_and_bundle(world, incident_of(world, cascade))
        return built.bundle.write(tmp / "bundle.zip"), built, str(opened.task_id)  # type: ignore[union-attr]


def test_repair_does_not_redo_the_implicit_task_and_the_receipt_passes(tmp_path: Path) -> None:
    path, built, app_task = asyncio.run(scenario(tmp_path))
    receipt = built.bundle.receipt
    task_entry = next(t for t in receipt["tasks"] if t["ref"] == f"task:{app_task}")
    assert task_entry["disposition"] == "not_redone"
    assert task_entry["redo_task"] is None and task_entry["as_of_seq"] is None
    assert "owner must re-run" in task_entry["note"]
    assert receipt["counts"]["tasks_not_redone"] == 1
    assert receipt["soundness"]["class"] == "unclaimed"
    channels = {(c["channel"], c["component"]) for c in receipt["unmediated_channels"]}
    assert ("external_app.model_calls", "ext-app") in channels
    assert ("external_app.internal_state", "ext-app") in channels
    assert [e for e in receipt["effects"] if e["action"] == "cancelled"], "payout not cancelled"
    assert [r for r in receipt["restored_versions"] if r["mode"] in ("restore", "tombstone")]
    steps = [
        e
        for e in built.bundle.files["events.jsonl"].decode().splitlines()
        if '"redo_task"' in e and app_task in e
    ]
    assert steps == []
    _, report = verify(path, built)
    assert failures(report) == [], report
    assert report["verdict"] == "pass"


def edit_receipt(path: Path, change: Any) -> Path:
    def edit(raw: bytes) -> bytes:
        receipt = json.loads(raw)
        change(receipt)
        return json.dumps(receipt, indent=2, sort_keys=True).encode()

    return mutate(path, "receipt.json", edit)


def test_rb_verify_rejects_an_implicit_task_that_is_marked_redone(tmp_path: Path) -> None:
    path, built, app_task = asyncio.run(scenario(tmp_path))

    def mark_redone(receipt: dict[str, Any]) -> None:
        for task in receipt["tasks"]:
            if task["ref"] == f"task:{app_task}":
                task["disposition"] = "redone"
        receipt["counts"]["tasks_redone"] += 1
        receipt["counts"]["tasks_not_redone"] = 0

    _, report = verify(edit_receipt(path, mark_redone), built)
    assert (5, "E_IMPLICIT_TASK") in [(i, code) for i, code, _ in failures(report)]


def test_rb_verify_rejects_a_receipt_that_hides_the_unmediated_channels(tmp_path: Path) -> None:
    path, built, _ = asyncio.run(scenario(tmp_path))

    def hide(receipt: dict[str, Any]) -> None:
        receipt["unmediated_channels"] = [
            c for c in receipt["unmediated_channels"] if c["component"] != "ext-app"
        ]
        receipt["soundness"]["class"] = "commission"

    _, report = verify(edit_receipt(path, hide), built)
    assert (3, "E_SOUNDNESS_MISMATCH") in [(i, code) for i, code, _ in failures(report)]


def test_the_bundle_logs_the_implicit_mode_on_the_task_start(tmp_path: Path) -> None:
    path, _, app_task = asyncio.run(scenario(tmp_path))
    with zipfile.ZipFile(path) as bundle:
        events = [json.loads(line) for line in bundle.read("events.jsonl").decode().splitlines()]
    starts = [e for e in events if e["kind"] == "task_start" and e["task_id"] == app_task]
    assert [s["payload"].get("mode") for s in starts] == ["implicit"]


WHY = "depends on the output of an external task the owner must re-run"


def test_a_task_that_reads_the_external_tasks_output_is_an_open_item_and_repair_finishes(
    tmp_path: Path,
) -> None:
    path, built, app_task = asyncio.run(scenario(tmp_path))
    receipt = built.bundle.receipt
    items = [i for i in receipt["open_items"] if i["why"] == WHY]
    assert len(items) == 1 and items[0]["approval"] == "not_required"
    ref = items[0]["ref"]
    assert ref.startswith("task:") and ref != f"task:{app_task}"
    assert ref not in {t["ref"] for t in receipt["tasks"]}
    assert f'"target": "{ref}"' not in "".join(
        line
        for line in built.bundle.files["events.jsonl"].decode().splitlines()
        if '"redo_task"' in line
    )
    assert [e for e in receipt["effects"] if e["action"] == "cancelled"]
    _, report = verify(path, built)
    assert failures(report) == [], report
    assert report["verdict"] == "pass"


def test_rb_verify_rejects_an_external_dependent_that_needs_approval_or_is_not_a_member(
    tmp_path: Path,
) -> None:
    path, built, _ = asyncio.run(scenario(tmp_path))

    def need_approval(receipt: dict[str, Any]) -> None:
        for item in receipt["open_items"]:
            if item["why"] == WHY:
                item["approval"] = "pending"

    _, report = verify(edit_receipt(path, need_approval), built)
    assert (5, "E_EXTERNAL_DEPENDENT") in [(i, code) for i, code, _ in failures(report)]

    def not_a_member(receipt: dict[str, Any]) -> None:
        for item in receipt["open_items"]:
            if item["why"] == WHY:
                item["ref"] = "task:task-not-in-the-damage-set"

    _, report = verify(edit_receipt(path, not_a_member), built)
    assert any(code.startswith("E_") for _, code, _ in failures(report))
