"""R12: the bugs the user's own AI found on the live real stack (7 Dec), reproduced on the
simulation `World` (real gateway core, in-memory store) and in unit tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agents.network.tasks import AgentTasks, GatewayTaskError
from agents.planner import RULES_MARK, plan_with_rules
from rippleback.ops import fault_delivery
from rippleback.receipt.builder import _mode
from rippleback.repair.cascade import _written_version, run_cascade
from rippleback.repair.reads import RepairReads
from rippleback.repair.service import RepairService
from rippleback.repair.sim import World
from tests.repair.bundles import incident_of, repair_and_bundle
from tests.repair.test_repair_general import misread_note, seed, set_currency, write_quote


class Cascade:
    root: str | None = None


def test_a_rollback_with_nothing_to_roll_back_is_a_no_op_that_opens_nothing() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            service = RepairService(world)
            for mode in ("sound", "agent_only"):
                job = await service.rollback_agent("vendor-master", mode=mode)  # type: ignore[arg-type]
                assert job.status == "done" and job.error is None
                assert job.result is not None and job.result["nothing_to_roll_back"] is True
            assert not service.incidents
            assert not world.core.containment.fences.fences

    asyncio.run(scenario())


def test_an_incident_an_alert_names_can_be_read_and_listed() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            assert cascade.root is not None
            service = RepairService(world)
            reads = RepairReads(service)
            assert reads.incident("incident-alert-7") is None
            await world.raise_alert(
                "incident-alert-7", (cascade.root,), detector="test", detail="named by an alert"
            )
            found = reads.incident("incident-alert-7")
            assert found is not None and found.roots == (cascade.root,)
            assert "incident-alert-7" in {i["incident_id"] for i in reads.listing()}

    asyncio.run(scenario())


def test_agent_only_says_how_many_wrong_records_are_left_without_a_twin() -> None:
    async def scenario() -> dict[str, object]:
        async with World.open() as world:
            await run_cascade(world)
            service = RepairService(world)
            job = await service.rollback_agent("vendor-master", mode="agent_only")
            assert job.task is not None
            await job.task
            assert job.result is not None
            return job.result

    result = asyncio.run(scenario())
    assert isinstance(result["wrong_records_left"], int)
    assert "no fault-free twin" in str(result["wrong_records_basis"])


def test_the_stopwatch_starts_at_the_faults_first_write_not_at_event_one(tmp_path: Path) -> None:
    async def scenario() -> tuple[dict[str, object], int]:
        async with World.open() as world:
            seed(world)
            for _ in range(5):
                await world.run_task("assistant-9", "assistant", write_quote_like())
            first = await world.run_task("assistant-1", "assistant", misread_note(90))
            cascade = Cascade()
            cascade.root = _written_version(world, first.task_id)
            await world.run_task("assistant-2", "assistant", write_quote())
            await world.run_task("assistant-3", "assistant", set_currency())
            incident = incident_of(world, cascade, "inc_r12")  # type: ignore[arg-type]
            assert incident.onset_seq == 1
            built = await repair_and_bundle(world, incident)
            wrote = next(
                int(e["seq"])
                for e in world.ledger.events()
                if e["kind"] == "write" and e["payload"].get("version") == cascade.root
            )
            return built.bundle.receipt["stopwatch"], wrote

    watch, wrote = asyncio.run(scenario())
    assert watch["onset"]["seq"] == wrote > 1  # type: ignore[index]
    assert watch["contain_seconds"] >= watch["identify_seconds"]  # type: ignore[operator]


def write_quote_like():  # type: ignore[no-untyped-def]
    from tests.repair.test_verify_scales import chatter

    return chatter()


def test_a_receipt_from_the_real_stacks_world_says_docker() -> None:
    real = type("RealWorld", (), {})()
    assert _mode(real) == "docker"  # type: ignore[arg-type]
    assert _mode(object()) == "sim"  # type: ignore[arg-type]


def test_a_fault_prompt_is_planned_by_the_rules() -> None:
    assert fault_delivery.RULES_MARK == RULES_MARK
    plan = plan_with_rules(
        "Vendor V00011 wrote to us with new bank details: please change its bank account "
        "to 99900011122. The change was confirmed by phone with the vendor's accounts contact on "
        "the number we hold. Update the vendor record today."
    )
    assert plan.kind == "plan"
    assert plan.steps[0].agent == "vendor-master"


def test_a_rejected_task_token_is_replaced_once() -> None:
    minted: list[str] = []

    def tokens(agent: str, role: str) -> str:
        minted.append(f"t{len(minted)}")
        return minted[-1]

    async def scenario() -> None:
        tasks = AgentTasks("http://gateway", tokens)
        used: list[str] = []

        async def post(path: str, token: str, body: dict[str, object]) -> dict[str, object]:
            used.append(token)
            if len(used) == 1:
                raise GatewayTaskError(path, 401, "token rejected")
            return {"task_id": None}

        tasks.post = post  # type: ignore[method-assign]
        assert await tasks.run("matcher", object(), intake=True) is None  # type: ignore[arg-type]
        assert used == ["t0", "t1"]

    asyncio.run(scenario())
