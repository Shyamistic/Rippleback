"""The sealed-prompt consumer: takes prompts from the gateway's intake and runs them.

The gateway queues what `POST /control/v1/sealed-tasks` receives. This consumer starts an
orchestrator task with `intake: true`, which takes the next prompt, and gives the orchestrator a
dispatcher: for each plan step the orchestrator writes, the dispatcher starts a task of the named
agent on it. One prompt at a time, so a step's result record can only belong to the prompt being
worked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..orchestrator import Dispatched, OrchestratorAgent
from .roster import build_roster
from .tasks import AgentTasks, GatewayTaskError


@dataclass(frozen=True, slots=True)
class Consumed:
    """One sealed prompt that was taken and answered (or failed to run)."""

    task_id: str
    result: dict[str, Any] | None
    error: str | None = None

    @property
    def outcome(self) -> str:
        if self.result is not None:
            return str(self.result.get("outcome"))
        return "error"


class SealedConsumer:
    def __init__(
        self,
        tasks: AgentTasks,
        agents: Mapping[str, Any] | None = None,
        orchestrator_id: str = "orchestrator",
    ) -> None:
        self._tasks = tasks
        self._agents = dict(agents) if agents is not None else build_roster()
        self._orchestrator_id = orchestrator_id
        self.dispatched: list[tuple[str, str, str | None]] = []
        """(role, step key, task id) of every step task run, for tests and the report."""

    async def run_once(self) -> Consumed | None:
        """Take one waiting prompt and answer it. None when no prompt is waiting."""
        run = await self._tasks.run(
            "orchestrator",
            OrchestratorAgent(self._dispatch),
            agent_id=self._orchestrator_id,
            intake=True,
        )
        if run is None:
            return None
        return Consumed(run.task_id, run.result, run.error)

    async def run_until_empty(self, limit: int = 1000) -> list[Consumed]:
        done: list[Consumed] = []
        while len(done) < limit and (taken := await self.run_once()) is not None:
            done.append(taken)
        return done

    async def run_forever(self, idle_s: float = 1.0) -> None:
        while True:
            try:
                taken = await self.run_once()
            except GatewayTaskError:
                taken = None  # refused (quarantined, fenced): wait and ask again
            if taken is None:
                await asyncio.sleep(idle_s)

    async def _dispatch(self, role: str, step_key: str) -> Dispatched:
        agent = self._agents.get(role)
        if agent is None:
            return Dispatched(None, f"no agent runs the role {role}")
        try:
            run = await self._tasks.run(role, agent, step_key=step_key)
        except Exception as error:  # a refused start or a broken connection: the step failed
            self.dispatched.append((role, step_key, None))
            return Dispatched(None, _plain(error))
        assert run is not None
        self.dispatched.append((role, step_key, run.task_id))
        return Dispatched(run.task_id, run.error)


def _plain(error: Exception) -> str:
    text = str(error)
    if "RB_QUARANTINED" in text:
        return "the agent is quarantined"
    if "RB_FENCED" in text:
        return "the agent's work is fenced while a repair runs"
    return f"{type(error).__name__}: {text}"[:200]
