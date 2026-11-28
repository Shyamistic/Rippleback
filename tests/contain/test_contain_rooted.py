"""The damage set rooted at one agent, the entry point `rollback_agent` needs (ops_mcp.md 5)."""

from __future__ import annotations

import anyio
from contain_support import rig, write_status

from rippleback.closure import InMemoryLedgerView
from rippleback.contain.rooted import agent_roots, agent_tasks, closure_for_agent


def test_the_closure_rooted_at_an_agent_follows_its_damage_into_other_agents_work() -> None:
    async def run() -> None:
        async with rig() as r:
            bad = await r.task("a1")
            vt = await write_status(r, bad, "invoice:INV-1", "tampered")
            healthy = await r.task("b1")
            built = await write_status(r, healthy, "invoice:INV-1", "approved")
            bystander = await r.task("c1")
            await write_status(r, bystander, "invoice:INV-2", "paid")
            view = InMemoryLedgerView.from_bodies(r.ledger.events())
            assert agent_roots(view, "a1") == [f"task:{bad.task_id}"]
            assert agent_tasks(view, "b1") == [healthy.task_id]
            assert agent_roots(view, "a1", since_seq=len(r.ledger) + 1) == []
            damage = closure_for_agent(view, "a1")
            assert {vt, built, f"task:{healthy.task_id}"} <= damage.refs
            assert f"task:{bystander.task_id}" not in damage.refs
            assert not closure_for_agent(view, "nobody").refs

    anyio.run(run)
