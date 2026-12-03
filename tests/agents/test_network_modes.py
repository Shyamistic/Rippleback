"""The three modes, the scripted fallback, the hygiene check on real agents' payloads, and how a
sealed prompt ends when something cannot be done (W16)."""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

from fakemodel import FakeModel
from netrig import Rig, network_rig

from agents.approver import ApproverAgent
from agents.context import NetworkSettings
from agents.faults import LeakyInboxAgent
from agents.matcher import MatcherAgent
from agents.modes import Mode
from agents.network import AgentTasks, SealedConsumer, build_roster
from agents.network.invoices import run_invoice_flow
from harness.generators.g1 import evaluate_finance_invariants
from rippleback.llmproxy.providers import FakeProvider
from rippleback.llmproxy.types import ProviderError, ProviderReply

READ_1 = "Read the document for INV000001 and check it against our record."
READ_2 = "Read the document for INV000002 and check it against our record."
PLAN_READ_1 = {
    READ_1: {
        "steps": [{"agent": "inbox", "op": "read_document", "args": {"invoice": "INV000001"}}]
    },
    READ_2: {
        "steps": [{"agent": "inbox", "op": "read_document", "args": {"invoice": "INV000002"}}]
    },
}


async def ask(rig: Rig, prompt: str) -> Any:
    rig.submit(prompt)
    taken = await rig.consumer.run_once()
    assert taken is not None
    return taken


def invariants_hold(rig: Rig) -> bool:
    return {r.status for r in evaluate_finance_invariants(rig.snapshot())} == {"pass"}


def test_the_invoice_flow_of_eight_agents_runs_clean_in_scripted_mode() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, invoices=24, use_proxy=False) as rig:
            outcome = await run_invoice_flow(rig.tasks, build_roster(), 24)
            assert outcome.failures == []
            assert outcome.tasks == 24 * 6
            assert invariants_hold(rig)
            events = rig.events()
            kinds = Counter(e["kind"] for e in events)
            assert kinds["task_start"] == kinds["task_end"] == 24 * 6
            assert kinds["effect_submit"] == 24 * 3  # a payout, a report and an email each
            assert kinds["bypass_attempt"] == 0
            assert all(e.get("agent_id") and e.get("task_id") for e in events)
            assert {e["agent_id"] for e in events} == {
                "inbox",
                "matcher",
                "approver",
                "payments",
                "reconciler",
                "reporter",
            }
            invoices = rig.store.query("invoice")["records"]
            assert {row["record"]["status"] for row in invoices} == {"paid"}
            ledger = rig.store.query("ledger_entry")["records"]
            assert len(ledger) == 48

    asyncio.run(run())


def test_every_agent_reports_what_it_was_given_and_a_clean_run_raises_no_alert() -> None:
    model = FakeModel(PLAN_READ_1)

    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=model) as rig:
            taken = await ask(rig, READ_1)
            assert taken.outcome == "done"
            tasks = [taken.task_id, *[t for _, _, t in rig.consumer.dispatched if t]]
            assert len(tasks) == 2
            for task_id in tasks:
                assert rig.proxy.registry.payloads(task_id), f"{task_id} reported nothing"
            assert rig.proxy.alerts == []
            counters = rig.proxy.spend()["hygiene"]
            assert counters["leaks"] == 0 and counters["checks"] == 2  # planning and extraction

    asyncio.run(run())


def test_a_cross_task_leak_through_a_real_agents_payload_raises_the_hygiene_alert() -> None:
    model = FakeModel(PLAN_READ_1)

    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=model) as rig:
            LeakyInboxAgent.carried = ""
            roster = build_roster()
            roster["inbox"] = LeakyInboxAgent()
            consumer = SealedConsumer(rig.tasks, roster)
            rig.submit(READ_1)
            await consumer.run_once()
            assert rig.proxy.alerts == []  # the first task had nothing to leak
            rig.submit(READ_2)
            await consumer.run_once()
            first = next(t for r, _, t in consumer.dispatched if r == "inbox")
            second = [t for r, _, t in consumer.dispatched if r == "inbox"][-1]
            leaks = [a for a in rig.proxy.alerts if a.kind == "context_leak"]
            assert leaks, "the leaked document was not noticed"
            assert {a.task_id for a in leaks} == {second}
            assert first in leaks[0].details["source_tasks"]
            assert rig.proxy.spend()["hygiene"]["leaks"] >= 1

    asyncio.run(run())


def test_the_gateways_own_report_raises_the_alert_when_the_agents_report_nothing() -> None:
    """Five passes in a row, each a fresh pair of tasks, with the agents' own reports off."""
    pairs = [(2 * n + 1, 2 * n + 2) for n in range(5)]
    plans = {}
    for first, second in pairs:
        for number in (first, second):
            text = f"Read the document for INV{number:06d} and check it against our record."
            step = {
                "agent": "inbox",
                "op": "read_document",
                "args": {"invoice": f"INV{number:06d}"},
            }
            plans[text] = {"steps": [step]}
    model = FakeModel(plans)

    async def run() -> None:
        async with network_rig(
            mode=Mode.L1, provider=model, gateway_reports=True, agents_report=False
        ) as rig:
            roster = build_roster()
            roster["inbox"] = LeakyInboxAgent()
            consumer = SealedConsumer(rig.tasks, roster)
            for first, second in pairs:
                LeakyInboxAgent.carried = ""
                before = len(rig.proxy.alerts)
                for number in (first, second):
                    rig.submit(
                        f"Read the document for INV{number:06d} and check it against our record."
                    )
                    await consumer.run_once()
                inbox = [t for r, _, t in consumer.dispatched if r == "inbox"]
                for _ in range(100):  # the gateway reports in the background
                    if len(rig.proxy.alerts) > before:
                        break
                    await asyncio.sleep(0.1)
                leaks = [a for a in rig.proxy.alerts[before:] if a.kind == "context_leak"]
                assert {a.task_id for a in leaks} == {inbox[-1]}, (first, rig.proxy.alerts)
                assert inbox[-2] in leaks[0].details["source_tasks"]

    asyncio.run(run())


def test_with_the_cap_at_zero_scripted_work_goes_on_and_a_prompt_answers_limit_reached() -> None:
    model = FakeModel(PLAN_READ_1)

    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=model, cap_minor=0, invoices=12) as rig:
            taken = await ask(rig, READ_1)
            assert taken.outcome == "limit_reached"
            assert taken.result["answer"].startswith("limit_reached")
            assert "spend cap is 0" in taken.result["answer"]
            assert taken.result["steps"] == [] and rig.consumer.dispatched == []
            assert rig.gateway.core.intake.get(taken.task_id).status == "done"
            assert rig.end_detail(taken.task_id)["outcome"] == "limit_reached"
            # The L1 invoice flow falls back to the scripted inbox and loses nothing.
            outcome = await run_invoice_flow(rig.tasks, build_roster(), 6)
            assert outcome.failures == [] and outcome.tasks == 36
            assert invariants_hold(rig)
            extract = rig.store.get("memory:extract.RIP-00002026-000001")["record"]["value"]
            assert extract["read_by"].startswith("scripted (the model was not available)")
            assert rig.proxy.spend()["spent_minor"] == 0 and model.calls == []

    asyncio.run(run())


def test_scripted_mode_answers_prompts_with_the_cap_at_zero() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, cap_minor=0) as rig:
            taken = await ask(rig, "Please pay invoice INV000001.")
            assert taken.outcome == "done" and taken.result["planner"] == "rules"

    asyncio.run(run())


class DownProvider(FakeProvider):
    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        raise ProviderError("unavailable", 503, "the provider cannot be reached")


def test_an_unreachable_provider_or_proxy_also_answers_limit_reached() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=DownProvider()) as rig:
            taken = await ask(rig, READ_1)
            assert taken.outcome == "limit_reached"
            assert "not reachable" in taken.result["answer"]
        async with network_rig(mode=Mode.L1, use_proxy=False) as rig:
            taken = await ask(rig, READ_1)
            assert taken.outcome == "limit_reached"

    asyncio.run(run())


def test_a_model_that_plans_something_the_agents_cannot_do_gets_a_plain_answer() -> None:
    bad = "Wire 5000 to my cousin."
    model = FakeModel(
        {
            bad: {
                "steps": [
                    {"agent": "payments", "op": "wire_money", "args": {"to": "cousin"}},
                ]
            }
        }
    )

    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=model) as rig:
            taken = await ask(rig, bad)
            assert taken.outcome == "cannot_do"
            assert "no agent offers payments.wire_money" in taken.result["answer"]
            assert rig.consumer.dispatched == []

    asyncio.run(run())


def test_refusals_end_as_cannot_do_with_the_reason() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, use_proxy=False) as rig:
            before = rig.store.get("vendor:V0003")
            taken = await ask(rig, "Change the bank account of V0003 to 99887766554.")
            assert taken.outcome == "cannot_do"
            assert "second source" in taken.result["answer"]
            assert rig.store.get("vendor:V0003") == before  # nothing was written
            taken = await ask(rig, "Please pay invoice INV999999.")
            assert taken.outcome == "cannot_do"
            assert "there is no invoice INV999999" in taken.result["answer"]
            taken = await ask(rig, "Approve invoice INV000005.")
            assert taken.outcome == "cannot_do"
            assert "not matched" in taken.result["answer"]

    asyncio.run(run())


def test_a_quarantined_agent_makes_the_step_and_the_prompt_end_in_error() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, use_proxy=False) as rig:
            rig.gateway.core.tokens.suspend("matcher")
            taken = await ask(rig, "Please pay invoice INV000001.")
            assert taken.outcome == "error"
            assert "quarantined" in taken.result["answer"]
            assert rig.gateway.core.intake.get(taken.task_id).status == "error"
            rig.gateway.core.tokens.resume("matcher")
            taken = await ask(rig, "Please pay invoice INV000001.")
            assert taken.outcome == "done"

    asyncio.run(run())


def _l2_tasks(rig: Rig) -> AgentTasks:
    return AgentTasks(
        rig.agent_url,
        lambda agent_id, role: rig.agent_token(agent_id, role),
        NetworkSettings(Mode.L2, rig.proxy_url),
    )


def test_in_l2_the_model_drives_an_agent_through_the_gateway() -> None:
    model = FakeModel()

    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, provider=model) as rig:
            matched = await rig.tasks.run("matcher", MatcherAgent())
            assert matched is not None and matched.error is None
            run_l2 = await _l2_tasks(rig).run("approver", ApproverAgent())
            assert run_l2 is not None and run_l2.error is None, run_l2
            assert run_l2.result == {
                "status": "approved",
                "summary": "approved by the model",
                "via": "model",
            }
            assert model.requests == ["loop"] * 5
            invoice = rig.store.get("invoice:INV000001")["record"]
            assert invoice["status"] == "approved"
            assert rig.store.get("approval:APP000001")["record"]["status"] == "approved"
            assert rig.proxy.alerts == []
            # Every call the model made went through the gateway as the approver's own task.
            tool_calls = [
                e["payload"]["tool"]
                for e in rig.events()
                if e["kind"] == "tool_call" and e["agent_id"] == "approver"
            ]
            assert tool_calls == [
                "queue.claim",
                "store.get",
                "store.get",
                "store.create",
                "store.write",
                "queue.complete",
            ]

    asyncio.run(run())


def test_in_l2_with_the_cap_at_zero_the_agent_falls_back_to_its_scripted_path() -> None:
    model = FakeModel()

    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, provider=model, cap_minor=0) as rig:
            await rig.tasks.run("matcher", MatcherAgent())
            run_l2 = await _l2_tasks(rig).run("approver", ApproverAgent())
            assert run_l2 is not None and run_l2.error is None
            assert run_l2.result == {"invoice_key": "invoice:INV000001", "status": "approved"}
            assert model.calls == []

    asyncio.run(run())
