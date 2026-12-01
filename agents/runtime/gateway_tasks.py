"""One task per run against the real gateway (CONTROL_API.md section 4).

The real gateway refuses a tool call that does not carry a task token, so a run is: start a task
with the agent's own token (`POST /agents/{id}/tasks`), run the agent in one fresh MCP session with
the task token, and end the task (`POST /agents/{id}/tasks/{task}/end`) whatever happened.
`AgentRuntime` in `runner.py` keeps serving the W05 fake, which has no tasks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from mcp.shared._httpx_utils import create_mcp_http_client

from .client import GatewayConnection, GatewaySession
from .runner import ScriptedAgent, TaskExecution
from .task import TaskContext

# An agent token lives at most 15 minutes; refresh well before that.
_REFRESH_AFTER_SECONDS = 300.0


class GatewayTaskError(RuntimeError):
    """The gateway refused to start or end a task."""

    def __init__(self, action: str, status: int, body: str) -> None:
        super().__init__(f"{action}: HTTP {status}: {body[:200]}")
        self.action = action
        self.status = status


@dataclass
class TaskRuntime:
    """Runs one agent identity's tasks. `base_url` is the agent listener, `http://gateway:8080`."""

    base_url: str
    agent_id: str
    role: str
    agent_token: str
    _issued_at: float = 0.0

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        self._issued_at = time.monotonic()

    async def run(self, agent: ScriptedAgent, *, redo_of: str | None = None) -> TaskExecution:
        """Open a task, run the agent in it, end the task (as `error` if the run fails)."""
        await self._refresh_if_old()
        body: dict[str, Any] = {} if redo_of is None else {"redo_of": redo_of}
        grant = await self._post(f"/agents/{self.agent_id}/tasks", self.agent_token, body)
        return await self.run_granted(agent, grant)

    async def claim_redo(self) -> dict[str, Any] | None:
        """The redo task the repair service queued for this agent, if one is waiting.

        The grant carries the task token, so the agent runs the redo exactly as it runs any
        task. The agent never chooses the epoch: the gateway issued the task.
        """
        await self._refresh_if_old()
        grant = await self._post(f"/agents/{self.agent_id}/redo", self.agent_token, {})
        return grant if grant.get("task_id") else None

    async def run_granted(self, agent: ScriptedAgent, grant: dict[str, Any]) -> TaskExecution:
        """Run the agent in a task the gateway already opened, and end the task."""
        task_id = str(grant["task_id"])
        task_token = str(grant["token"])
        status, detail = "ok", ""
        try:
            connection = GatewayConnection(
                f"{self.base_url}/agents/{self.agent_id}/mcp", task_token
            )
            async with GatewaySession(connection) as session:
                context = TaskContext(
                    task_id=task_id,
                    role=self.role,
                    context_id=str(grant.get("context_id", f"context:{task_id}")),
                    gateway=session,
                )
                result = await agent.run(context)
        except BaseException as error:
            status, detail = "error", f"{type(error).__name__}: {error}"[:300]
            raise
        finally:
            try:
                await self._post(
                    f"/agents/{self.agent_id}/tasks/{task_id}/end",
                    task_token,
                    {"status": status, "detail": detail},
                )
            except GatewayTaskError:
                if status == "ok":  # do not hide the run's own error behind a failed end
                    raise
        return TaskExecution(task_id=task_id, role=self.role, result=result)

    async def _refresh_if_old(self) -> None:
        if time.monotonic() - self._issued_at < _REFRESH_AFTER_SECONDS:
            return
        fresh = await self._post(f"/agents/{self.agent_id}/token", self.agent_token, {})
        self.agent_token = str(fresh["token"])
        self._issued_at = time.monotonic()

    async def _post(self, path: str, token: str, body: dict[str, Any]) -> dict[str, Any]:
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http:
            response = await http.post(f"{self.base_url}{path}", json=body)
        if response.status_code >= 300:
            raise GatewayTaskError(path, response.status_code, response.text)
        decoded = response.json()
        if not isinstance(decoded, dict):
            raise GatewayTaskError(path, response.status_code, "the answer is not a JSON object")
        return decoded
