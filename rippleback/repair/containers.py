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
from .model import RedoOutcome, RedoSpec, task_id_of
from .planner import CANNOT_RERUN
from .redo import RedoScheduler, RedoSession
from .runtime import Reply, TaskRun

REDO_TIMEOUT_SECONDS = 180.0

REDOABLE_KINDS = frozenset({"queue", "step"})
"""The kinds of task the container redo can re-run: a task that claims from its queue, and a task
that works one plan step (the grant names the step, and the worker runs that step again). A task
of any other kind is recorded as not redone with its reason, and the repair goes on (D00-73)."""


def task_kind(original: TaskRun) -> str:
    """What the original task was, from its role and its first recorded call.

    `queue`: it claimed an item from its queue first. `step`: it read a plan step from memory
    first (the sealed-prompt flow). `orchestrator` and `assistant` are roles whose tasks take a
    prompt. Anything else is `unknown`.
    """
    if original.role in ("orchestrator", "assistant"):
        return original.role
    first = original.calls[0].tool if original.calls else None
    if first == "queue.claim":
        return "queue"
    if first == "memory.get":
        return "step"
    return "unknown"


def cannot_rerun_reason(kind: str, original: TaskRun) -> str:
    """Why a task of this kind is not re-run, in plain words (the note of the receipt entry)."""
    if kind == "orchestrator":
        return (
            "an orchestrator task takes a sealed prompt and dispatches other agents' steps, "
            "which a repair cannot re-dispatch; submit the prompt again"
        )
    if kind == "assistant":
        return "an assistant task is a model run on a prompt the repair does not hold"
    first = original.calls[0].tool if original.calls else "no call"
    return f"the redo path does not know how to re-run a task that starts with {first}"


def not_redone(ref: str, why: str) -> str:
    """The detail of the `open_item` step that records a task as not redone (D00-73)."""
    return f"{CANNOT_RERUN} not redone: {why}"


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
        redoable: list[RedoSpec] = []
        step_keys: dict[str, str] = {}
        for spec in self.specs:
            original = book.get(task_id_of(spec.task))
            kind = task_kind(original)
            if kind in REDOABLE_KINDS:
                redoable.append(spec)
                if kind == "step":  # the step the task worked, named by its first call
                    step_keys[spec.task] = str(original.calls[0].arguments["key"])
            else:
                await ctx.not_redone_task(
                    spec.task, not_redone(spec.task, cannot_rerun_reason(kind, original))
                )
        self.specs = redoable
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
                    **({"step_key": step_keys[spec.task]} if spec.task in step_keys else {}),
                }
            )
        watchers = [asyncio.create_task(self._watch(s)) for s in sessions]
        server = asyncio.create_task(self._serve(len(sessions)))
        try:
            await asyncio.wait_for(asyncio.gather(server, *watchers), REDO_TIMEOUT_SECONDS)
        except TimeoutError:
            for task in (server, *watchers):
                task.cancel()
        finally:
            for session in sessions:
                self.router.sessions.pop(session.task_id, None)
        # A redo that was not served or did not finish is recorded as not redone with its reason,
        # and the others are kept: one task the redo path could not run never ends the repair.
        for session in [s for s in sessions if core.task_status.get(s.task_id) != "ok"]:
            record = core.tasks.get(session.task_id)
            if record is not None and record.open:
                grants = core.redo_grants.get(record.agent_id)
                if grants is not None:
                    for queued in [g for g in grants if g["task_id"] == session.task_id]:
                        grants.remove(queued)
                await core.end_task(
                    self._identities[session.task_id], "error", "abandoned by the repair"
                )
                why = (
                    f"its redo was not served in {REDO_TIMEOUT_SECONDS:.0f} s "
                    "(no redo worker took it)"
                )
            else:
                why = f"its redo ended as {core.task_status.get(session.task_id, 'an error')}"
            await ctx.not_redone_task(session.spec.task, not_redone(session.spec.task, why))
        served = [s for s in sessions if core.task_status.get(s.task_id) == "ok"]
        outcomes: list[RedoOutcome] = []
        view = ctx.world.view(below_epoch=ctx.epoch + 1)
        for session in served:
            spec = session.spec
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
