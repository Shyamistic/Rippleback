"""The control-API operations: preview, approve, execute and rollback_agent, with job ids."""

from __future__ import annotations

import asyncio
from typing import Any

from rippleback.repair.cascade import EVIL_ACCOUNT, GOOD_ACCOUNT, run_cascade
from rippleback.repair.service import RepairService
from rippleback.repair.sim import World


async def wait(service: RepairService, job_id: str) -> dict[str, Any]:
    job = service.job(job_id)
    assert job.task is not None
    await job.task
    return job.describe()


def test_preview_approve_execute_with_a_job_id_and_an_approval_gate() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            world.clock.advance(120)
            await world.release_due()  # both payouts are with the bank: the refund is gated
            service = RepairService(world)
            assert cascade.root is not None
            service.open_incident("inc_0007", (cascade.root,))
            shown = service.preview("inc_0007")
            assert shown["counts"]["compensate_effect"] == 1 and shown["needs_approval"]
            first = await service.execute("inc_0007", idempotency_key="k1")
            waiting = await wait(service, first.job_id)
            assert waiting["status"] == "awaiting_approval"
            assert waiting["result"]["open_items"][0]["approval"] == "pending"
            status, approved = await service.approve("inc_0007", {"approved_by": "operator-1"})
            assert status == 201 and approved["approved_by"] == "operator-1"
            # the same key returns the same job and does not run twice
            again = await service.execute("inc_0007", idempotency_key="k1")
            assert again.job_id == first.job_id
            second = await service.execute("inc_0007", idempotency_key="k2")
            done = await wait(service, second.job_id)
            assert done["status"] == "done" and done["result"]["receipt_available"]
            assert done["result"]["counts"]["effects_compensated"] == 1
            assert [e["entry_type"] for e in world.bank.statement()["entries"]].count("refund") == 1

    asyncio.run(scenario())


def test_rollback_agent_repairs_the_downstream_work_and_agent_only_does_not() -> None:
    async def sound() -> tuple[dict[str, Any], dict[str, Any]]:
        async with World.open() as world:
            await run_cascade(world)
            service = RepairService(world)
            job = await service.rollback_agent("vendor-master")
            result = await wait(service, job.job_id)
            return result, world.state()

    async def naive() -> dict[str, Any]:
        async with World.open() as world:
            await run_cascade(world)
            service = RepairService(world)
            job = await service.rollback_agent("vendor-master", mode="agent_only")
            result = await wait(service, job.job_id)
            assert result["status"] == "done", result
            return world.state()

    result, repaired = asyncio.run(sound())
    assert result["status"] == "done", result
    assert result["result"]["counts"]["tasks_cancelled"] == 1
    assert repaired["vendor_bank_account:VBA-V1"]["account_number"] == f"{GOOD_ACCOUNT}-V1"
    assert repaired["payment:PMT-INV1"]["payee_account_id"] == f"{GOOD_ACCOUNT}-V1"
    left = asyncio.run(naive())
    # B1 undid only the agent's own write: the payment still names the poisoned account.
    assert left["payment:PMT-INV1"]["payee_account_id"] == EVIL_ACCOUNT
