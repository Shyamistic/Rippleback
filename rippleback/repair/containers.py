"""Redo for agents that run in containers: a re-queued task served by the gateway.

In the simulation a redo runs the original task's Python `Program`. A container has none, so the
redo is a new task of the same agent, in the repair epoch, that the agent's own worker picks up
and runs from the start with its normal code. The gateway answers each call that task makes, and
that is where the redo protocol of `repair.redo` lives:

- the calls before the original's first tainted input are answered from the call journal and not
  run again, so a partly tainted task never repeats a clean effect (strategy.md rule 7);
- from there on the j-th call is aligned with the j-th call of the original's suffix. A read is
  served as of the aligned position with repairs overlaid (`store.get_many_as_of`,
  `store.query_as_of`), mapped to record keys through the version table (D00-57);
- the calls of all redone tasks are served together in increasing order of aligned position, so a
  redone task that reads what another redone task writes sees its redo (Theorem 2(b));
- an effect a redo submits carries `rb-repair:<incident>:<epoch>:<original task>:<ordinal>`
  (D00-47), and effects of the original that had left the outbox are compensated by the repair
  context (`Outbox.compensate`), not here.

The agent never learns that it is being redone. It asks for its redo task with its own token
(`POST /agents/<id>/redo`), which returns only a grant the repair service queued for that agent;
it cannot open a repair-epoch task itself (`agent_api` starts epoch 0 always).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from collections.abc import Mapping
from typing import Any

import mcp_types as types

from rippleback.gateway.errors import ErrorCode, error_result
from rippleback.gateway.repair_role import REPAIR_TOOLS
from rippleback.gateway.tasks import TaskRecord

from .journal import no_program
from .model import RedoOutcome, RepairError, task_id_of
from .redo import RedoScheduler, RedoSession
from .runtime import Reply, TaskRun

REDO_TIMEOUT_SECONDS = 180.0


def to_result(reply: Reply) -> types.CallToolResult:
    """A `Reply` as the tool result an agent receives."""
    text = json.dumps(reply.data, sort_keys=True, separators=(",", ":"))
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structured_content=reply.data,
        is_error=not reply.ok,
    )


class RedoRouter:
    """The gateway's `call_router`: calls of a redone task go to its session, others pass."""

    def __init__(self) -> None:
        self.sessions: dict[str, RedoSession] = {}

    async def route(
        self, task: TaskRecord, tool: str, arguments: Mapping[str, Any]
    ) -> types.CallToolResult | None:
        session = self.sessions.get(task.task_id)
        if session is None:
            return None
        if tool in REPAIR_TOOLS:
            # The repair tools are the scheduler's. A redone agent that names one is refused,
            # whatever its epoch lets it do elsewhere.
            return error_result(ErrorCode.DENIED, f"{tool} is not available to an agent")
        try:
            reply = await session.call(tool, **dict(arguments))
        except Exception as error:  # a call the scheduler could not serve reaches the agent
            return error_result(ErrorCode.UPSTREAM_UNAVAILABLE, f"redo call failed: {error}"[:300])
        return to_result(reply)


class ContainerRedoScheduler(RedoScheduler):
    """`RedoScheduler` over tasks that agent containers run: it queues grants and serves calls."""

    def __init__(self, *args: Any, router: RedoRouter, **kwargs: Any) -> None:  # noqa: ANN401
        super().__init__(*args, **kwargs)
        self.router = router

    async def run(self) -> tuple[RedoOutcome, ...]:
        ctx = self.ctx
        core, book = ctx.world.core, ctx.world.book
        sessions: list[RedoSession] = []
        self._identities = {}
        for spec in self.specs:
            original = book.get(task_id_of(spec.task))
            grant = await core.start_task(
                original.agent_id,
                original.role,
                redo_of=spec.task,
                epoch=ctx.epoch,
                config_version=original.config_version,
            )
            assert grant is not None
            identity = core.tokens.verify(grant.token, declared_agent=original.agent_id)
            redo = TaskRun(
                grant.task_id,
                original.agent_id,
                original.role,
                no_program,
                epoch=ctx.epoch,
                redo_of=spec.task,
                config_version=original.config_version,
            )
            book.add(redo)
            self.runs[spec.task] = redo
            session = RedoSession(self, spec, original, redo, grant.task_id)
            sessions.append(session)
            self._identities[grant.task_id] = identity
            self.router.sessions[grant.task_id] = session
            core.redo_grants.setdefault(original.agent_id, deque()).append(
                {
                    "task_id": grant.task_id,
                    "token": grant.token,
                    "expires_at": grant.expires_at,
                    "context_id": grant.context_id,
                    "config_version": grant.config_version,
                    "epoch": grant.epoch,
                    "redo_of": spec.task,
                }
            )
        watchers = [asyncio.create_task(self._watch(s)) for s in sessions]
        server = asyncio.create_task(self._serve(len(sessions)))
        try:
            await asyncio.wait_for(asyncio.gather(server, *watchers), REDO_TIMEOUT_SECONDS)
        except TimeoutError as error:
            for task in (server, *watchers):
                task.cancel()
            waiting = [
                s.task_id
                for s in sessions
                if (t := core.tasks.get(s.task_id)) is not None and t.open
            ]
            raise RepairError(
                f"the redo of {len(waiting)} task(s) was not served in "
                f"{REDO_TIMEOUT_SECONDS:.0f} s ({', '.join(waiting)}): is a redo worker running "
                "in each agent's container?"
            ) from error
        finally:
            for session in sessions:
                self.router.sessions.pop(session.task_id, None)
        failed = [
            f"{s.spec.task} as {s.task_id} ({core.task_status.get(s.task_id, 'never ended')})"
            for s in sessions
            if core.task_status.get(s.task_id) != "ok"
        ]
        if failed:
            raise RepairError("redone task(s) did not finish: " + "; ".join(failed))
        outcomes: list[RedoOutcome] = []
        view = ctx.world.view(below_epoch=ctx.epoch + 1)
        for spec, session in zip(self.specs, sessions, strict=True):
            seq = await ctx.log_step(
                "redo_task",
                spec.task,
                "done",
                f"redone as task:{session.task_id} in the agent's container; reads served as of "
                f"the original position with repairs overlaid",
                from_seq=spec.from_seq,
                redo_task=f"task:{session.task_id}",
            )
            ctx.redone[spec.task] = (f"task:{session.task_id}", spec.from_seq, seq)
            outcomes.append(
                RedoOutcome(
                    spec.task, f"task:{session.task_id}", view.footprint(session.task_id, 1)
                )
            )
        return tuple(outcomes)

    async def _watch(self, session: RedoSession) -> None:
        """The redo task is finished when its agent has ended it."""
        core = self.ctx.world.core
        deadline = time.monotonic() + REDO_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            task = core.tasks.get(session.task_id)
            if task is None or not task.open:
                break
            await asyncio.sleep(0.05)
        self._finished += 1
        self._changed.set()
