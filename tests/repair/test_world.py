"""The simulation world: scripted agents through the real GatewayCore, store and outbox."""

from __future__ import annotations

import asyncio

from rippleback.closure import closure
from rippleback.repair.cascade import EVIL_ACCOUNT, run_cascade
from rippleback.repair.sim import World


def test_cascade_runs_through_the_gateway_and_the_closure_finds_it() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            assert cascade.root is not None
            state = world.state()
            assert state["vendor_bank_account:VBA-V1"]["account_number"] == EVIL_ACCOUNT
            assert state["payment:PMT-INV1"]["payee_account_id"] == EVIL_ACCOUNT
            damage = closure([cascade.root], world.view())
            refs = damage.refs
            assert f"task:{cascade.payments['INV1'].task_id}" in refs
            assert f"task:{cascade.ledgers['INV1'].task_id}" in refs
            # the second vendor's lane is not touched
            assert f"task:{cascade.payments['INV2'].task_id}" not in refs
            assert any(r.startswith("effect:") for r in refs)
            assert world.ledger.verify_chain().ok

    asyncio.run(scenario())
