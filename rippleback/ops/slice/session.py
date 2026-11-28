"""Run one W05 agent task in a fresh gateway session that unwinds even when opening it fails.

`agents.runtime.GatewaySession.__aenter__` enters the HTTP client, the MCP transport and the
session on an exit stack and then calls `initialize` and `list_tools`. When either is cancelled,
for example by a reset or a shutdown while a task is starting, or fails, the exception leaves
`__aenter__` with the stack still open, so `__aexit__` never runs. The transport's task group then
stays entered, and anyio later raises "Attempted to exit a cancel scope that isn't the current
task's current cancel scope" in whatever runs next, which can take down the slice's task group.
`TaskSession` unwinds the stack with the same exception, in the same task, in last-in-first-out
order, exactly as an `async with` would have. The fix belongs in W05's runtime (NOTES.md, W29).
"""

from __future__ import annotations

from typing import Any

from agents.runtime import GatewayConnection, GatewaySession, TaskContext
from agents.runtime.runner import ScriptedAgent


class TaskSession(GatewaySession):
    """W05's gateway session, unwound when opening it raises."""

    async def __aenter__(self) -> GatewaySession:
        try:
            entered = await super().__aenter__()
        except BaseException as error:
            self._session = None
            await self._stack.__aexit__(type(error), error, error.__traceback__)
            raise
        return entered


async def run_agent(
    connection: GatewayConnection, task_id: str, role: str, agent: ScriptedAgent
) -> dict[str, Any]:
    """What `agents.runtime.AgentRuntime.run_task` does, with a `TaskSession`."""
    async with TaskSession(connection) as gateway:
        context = TaskContext(
            task_id=task_id, role=role, context_id=f"context:{task_id}", gateway=gateway
        )
        result = await agent.run(context)
    return result
