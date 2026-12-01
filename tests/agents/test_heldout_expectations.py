"""The held-out prompts' expectations are reachable: a correct plan, through the real gateway and
agents, ends every one of them as expected and in the expected end state. This checks the
expectations and the scorer; it says nothing about a model. The live run is `live_heldout.py`."""

from __future__ import annotations

import asyncio

from endstate import flatten
from fakemodel import FakeModel
from heldout_prompts import CASES
from netrig import network_rig

from agents.modes import Mode


def test_a_correct_plan_meets_every_held_out_expectation() -> None:
    model = FakeModel({case.text: case.ideal_plan for case in CASES})

    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=model, invoices=24) as rig:
            for case in CASES:
                before = flatten(rig.snapshot())
                rig.submit(case.text)
                taken = await rig.consumer.run_once()
                assert taken is not None and taken.error is None, case.text
                assert taken.outcome == case.outcome, (case.text, taken.result)
                assert case.answer_has in str(taken.result["answer"]), (case.text, taken.result)
                assert case.state.score(before, flatten(rig.snapshot())) == [], case.text

    asyncio.run(run())


def test_the_scorer_fails_a_stray_write_and_a_missing_change() -> None:
    from endstate import paid

    before = {
        "invoice:INV000010": {"status": "received"},
        "invoice:INV000011": {"status": "received"},
    }
    after = {"invoice:INV000010": {"status": "paid"}, "invoice:INV000011": {"status": "paid"}}
    assert paid(10).score(before, after) == ["unexpected change to invoice:INV000011"]
    assert paid(10).score(before, before) == [
        "invoice:INV000010.status is 'received', expected 'paid'"
    ]
