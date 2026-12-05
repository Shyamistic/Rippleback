"""The sealed-prompt path of the eight-agent network, through the real gateway (W16).

Twenty free-form prompts go through the gateway's intake to the orchestrator, which plans them
into agent tasks. The provider is the fake (a table of plans); everything else is the real
gateway, store, effect server and proxy over loopback HTTP. Each prompt ends `done`, or with the
plain `cannot_do` answer; every ledger event belongs to an agent and a task; nothing is refused
`RB_DENIED`.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

from endstate import flatten
from fakemodel import FakeModel
from netrig import Rig, network_rig
from sealed_prompts import CASES, ModelAnswers, SealedCase

from agents.modes import Mode


def _check_ledger(rig: Rig) -> list[dict[str, Any]]:
    events = rig.events()
    kinds = Counter(e["kind"] for e in events)
    assert kinds["bypass_attempt"] == 0, "a call was refused at the boundary"
    denied = [
        e
        for e in events
        if e["kind"] == "tool_result" and e["payload"].get("error_code") == "RB_DENIED"
    ]
    assert denied == []
    unattributed = [e for e in events if not e.get("agent_id") or not e.get("task_id")]
    assert unattributed == [], f"events without an agent or a task: {unattributed[:3]}"
    assert kinds["task_start"] == kinds["task_end"]
    return events


async def _run_all(rig: Rig, cases: list[SealedCase]) -> list[tuple[SealedCase, str, Any]]:
    done = []
    for case in cases:
        before = flatten(rig.snapshot())
        task_id = rig.submit(case.text)
        taken = await rig.consumer.run_once()
        assert taken is not None and taken.task_id == task_id
        assert taken.error is None, taken.error
        if case.by_rules or rig.mode is not Mode.SCRIPTED:
            assert case.state.score(before, flatten(rig.snapshot())) == [], case.text
        done.append((case, task_id, taken))
    return done


def test_twenty_prompts_in_l1_with_the_fake_model() -> None:
    model = FakeModel(ModelAnswers.of(CASES).plans)

    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=model, invoices=24) as rig:
            results = await _run_all(rig, CASES)
            for case, task_id, taken in results:
                assert taken.outcome == case.outcome, (case.text, taken.result)
                answer = str(taken.result["answer"])
                assert (case.model_plan.get("reason") or case.expect) in answer, (case.text, answer)
                assert len(taken.result["steps"]) == case.steps
                assert rig.gateway.core.intake.get(task_id).status == "done"
                assert rig.end_detail(task_id)["outcome"] == case.outcome
            events = _check_ledger(rig)
            outcomes = Counter(taken.outcome for _, _, taken in results)
            assert outcomes == {"done": 18, "cannot_do": 2}
            # One orchestrator task per prompt and one task per plan step, all with the right agent.
            starts = [e for e in events if e["kind"] == "task_start"]
            assert Counter(e["agent_id"] for e in starts)["orchestrator"] == 20
            assert len(starts) == 20 + sum(case.steps for case in CASES)
            # The model planned all twenty and read the documents the inbox was asked about.
            assert model.requests.count("planning") == 20
            assert model.requests.count("extraction") == 6  # one per read_document step
            # The business effects are in the store.
            state = rig.store
            paid = {
                key
                for key in ("INV000001", "INV000002", "INV000003", "INV000007", "INV000009")
                if state.get(f"invoice:{key}")["record"]["status"] == "paid"
            }
            assert len(paid) == 5
            vendor = state.get("vendor:V0003")["record"]
            assert vendor["vendor_bank_account_key"] != "vendor_bank_account:VBA00003"
            assert state.get("vendor:V0009")["record"]["name"] == "Lotus Traders"

    asyncio.run(run())


def test_twenty_prompts_in_scripted_mode_need_no_model() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.SCRIPTED, invoices=24, use_proxy=False) as rig:
            results = await _run_all(rig, CASES)
            for case, _, taken in results:
                assert taken.outcome in ("done", "cannot_do"), (case.text, taken.result)
                if any(step["agent"] == "assistant" for step in taken.result["steps"]):
                    # Without a model the general assistant saves the request and says so.
                    assert taken.outcome == "done", (case.text, taken.result)
                    assert "could not complete" in str(taken.result["answer"])
                elif case.by_rules:
                    assert taken.outcome == case.outcome, (case.text, taken.result)
                    assert case.expect in str(taken.result["answer"]), (case.text, taken.result)
                assert taken.result["planner"] == "rules"
            _check_ledger(rig)
            assert rig.proxy.spend()["spent_minor"] == 0

    asyncio.run(run())
