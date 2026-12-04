"""Who may open a task of a repair epoch, and what a quarantine does not stop (D00-59, D00-67).

D00-59 lets any task of a repair epoch (1 and above) call the store's repair tools, because a redo
runs as the original agent. That is safe only if an agent cannot open such a task itself. These
tests drive the real gateway over its HTTP listeners.
"""

from __future__ import annotations

from collections import deque

import anyio
from gateway_support import http_rig

from rippleback.gateway.repair_role import REPAIR_ROLE, is_repair_caller
from rippleback.gateway.tokens import TokenRejected


def test_an_agent_token_cannot_start_a_task_in_a_repair_epoch() -> None:
    async def run() -> None:
        async with http_rig() as r:
            token = await r.agent_token()
            async with r.agent_client(token) as http:
                started = await http.post(
                    "/agents/matcher-1/tasks",
                    json={"epoch": 1, "role": REPAIR_ROLE, "redo_of": "task:t_1"},
                )
            assert started.status_code == 201
            task = r.gateway.core.tasks.get(started.json()["task_id"])
            assert task is not None
            # The epoch and the role in the body were not read; the task is epoch 0 under the
            # agent's own role, so the repair tools refuse it.
            assert task.epoch == 0 and task.role == "matcher"
            assert not is_repair_caller(task.role, task.epoch)
            assert started.json()["epoch"] == 0
            assert started.json()["task_id"] not in r.gateway.core.tokens.exempt_tasks
            [start] = [e for e in r.of_kind("task_start") if e["task_id"] == task.task_id]
            assert start.get("epoch", 0) == 0

    anyio.run(run)


def test_an_agent_cannot_reach_a_repair_tool_by_any_endpoint_it_has() -> None:
    """The agent listener has task, token, redo and MCP endpoints, and none changes an epoch."""

    async def run() -> None:
        async with http_rig() as r:
            token = await r.agent_token()
            async with r.agent_client(token) as http:
                # With no redo task queued for it, the redo endpoint hands out nothing.
                nothing = await http.post("/agents/matcher-1/redo", json={})
                assert nothing.status_code == 200 and nothing.json()["task_id"] is None
                # A token minted for the agent cannot ask for another agent's redo work.
                other = await http.post("/agents/payments-1/redo", json={})
                assert other.status_code == 403
            # The policy refuses the repair tools to an epoch-0 task, whatever it claims.
            assert not is_repair_caller("matcher", 0)

    anyio.run(run)


def test_an_agent_collects_only_the_redo_task_the_repair_service_queued_for_it() -> None:
    async def run() -> None:
        async with http_rig() as r:
            core = r.gateway.core
            token = await r.agent_token()
            # What the repair service does: open a task in the repair epoch and queue its grant.
            grant = await core.start_task("matcher-1", "matcher", epoch=1, redo_of="task:t_1")
            assert grant is not None
            core.redo_grants.setdefault("matcher-1", deque()).append(
                {"task_id": grant.task_id, "token": grant.token, "epoch": grant.epoch}
            )
            async with r.agent_client(token) as http:
                got = await http.post("/agents/matcher-1/redo", json={})
                assert got.status_code == 200 and got.json()["task_id"] == grant.task_id
                again = await http.post("/agents/matcher-1/redo", json={})
                assert again.json()["task_id"] is None  # handed out once
            other = await r.agent_token("payments-1", "payments")
            async with r.agent_client(other) as http:
                assert (await http.post("/agents/payments-1/redo", json={})).json()[
                    "task_id"
                ] is None

    anyio.run(run)


def test_a_quarantine_does_not_stop_the_redo_task_of_the_quarantined_agent() -> None:
    async def run() -> None:
        async with http_rig() as r:
            core = r.gateway.core
            epoch0_task, epoch0_token = await r.task_token()
            await core.containment.quarantine("matcher-1", "test")
            # The agent's own task token is refused: that is the quarantine.
            try:
                core.tokens.verify(epoch0_token, declared_agent="matcher-1")
            except TokenRejected as refused:
                assert refused.reason.value == "suspended"
            else:
                raise AssertionError("a quarantined agent's token was accepted")
            # Its epoch-0 tasks cannot start; its repair-epoch redo task can, and runs.
            token = await r.agent_token("matcher-1", "matcher")
            async with r.agent_client(token) as http:
                assert (await http.post("/agents/matcher-1/tasks", json={})).status_code == 403
            grant = await core.start_task("matcher-1", "matcher", epoch=1, redo_of="task:t_1")
            assert grant is not None
            identity = core.tokens.verify(grant.token, declared_agent="matcher-1")
            assert identity.task_id == grant.task_id
            _ = epoch0_task

    anyio.run(run)
