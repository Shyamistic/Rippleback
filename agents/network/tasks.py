"""One task per run against the gateway's agent API, for the eight-agent network (CONTROL_API.md 4).

A run is: start a task with the agent's own token (`POST /agents/{id}/tasks`, with `intake: true`
for the orchestrator), run the agent in one fresh MCP session with the task token, and end the task
(`POST /agents/{id}/tasks/{task}/end`) whatever happened. It is the same protocol as the task
runtime of R2a, extended with the two things the sealed path needs: intake, and ending a task with
the orchestrator's answer as its detail.
"""

from __future__ import annotations

import inspect
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from mcp.shared._httpx_utils import create_mcp_http_client

from ..context import Agent, Bound, NetworkSettings
from ..runtime.client import GatewayConnection, GatewaySession
from ..runtime.task import TaskContext

TOKEN_REFRESH_S = 300.0
"""An agent token lives at most 15 minutes; it is renewed well before that."""
DETAIL_LIMIT = 900

TokenSource = Callable[[str, str], str | Awaitable[str]]
"""(agent id, role) -> a fresh agent token, from whoever provisions agents."""


class GatewayTaskError(RuntimeError):
    def __init__(self, action: str, status: int, body: str) -> None:
        super().__init__(f"{action}: HTTP {status}: {body[:200]}")
        self.action = action
        self.status = status
        self.body = body


@dataclass(frozen=True, slots=True)
class TaskRun:
    task_id: str
    agent_id: str
    result: dict[str, Any] | None
    error: str | None = None


class AgentTasks:
    """Runs tasks for agents named by id. `base_url` is the agent listener, `http://gateway:8080`."""

    def __init__(
        self,
        base_url: str,
        tokens: TokenSource,
        settings: NetworkSettings | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._tokens = tokens
        self.settings = settings or NetworkSettings()
        self._issued: dict[str, tuple[str, float]] = {}

    async def _token(self, agent_id: str, role: str) -> str:
        known = self._issued.get(agent_id)
        if known is None or time.monotonic() - known[1] > TOKEN_REFRESH_S:
            fresh = self._tokens(agent_id, role)
            known = (await fresh if inspect.isawaitable(fresh) else fresh, time.monotonic())
            self._issued[agent_id] = known
        return known[0]

    async def run(
        self,
        role: str,
        agent: Agent,
        *,
        agent_id: str | None = None,
        step_key: str | None = None,
        intake: bool = False,
    ) -> TaskRun | None:
        """Run one task. Returns None when `intake` finds no sealed prompt waiting.

        Raises `GatewayTaskError` when the gateway refuses to start the task (a quarantined agent,
        a fence on its configuration). A failure inside the task is returned in `error`, after the
        task was ended as `error`.
        """
        identity = agent_id or role
        path, body = f"/agents/{identity}/tasks", ({"intake": True} if intake else {})
        try:
            grant = await self.post(path, await self._token(identity, role), body)
        except GatewayTaskError as error:
            if error.status != 401:
                raise
            # The gateway no longer accepts the token this process holds (it restarted, or the
            # token aged out): mint a new one once instead of failing the task.
            self._issued.pop(identity, None)
            grant = await self.post(path, await self._token(identity, role), body)
        if grant.get("task_id") is None:
            return None
        task_id = str(grant["task_id"])
        task_token = str(grant["token"])
        status, detail = "ok", ""
        result: dict[str, Any] | None = None
        error: str | None = None
        try:
            connection = GatewayConnection(f"{self._base}/agents/{identity}/mcp", task_token)
            async with GatewaySession(connection) as session:
                context = TaskContext(
                    task_id=task_id,
                    role=role,
                    context_id=str(grant.get("context_id", f"context:{task_id}")),
                    gateway=session,
                )
                prompt = grant.get("prompt")
                result = await Bound(
                    agent,
                    self.settings,
                    step_key=step_key,
                    prompt=prompt if isinstance(prompt, str) else None,
                ).run(context)
            status, detail = _ending(result)
        except Exception as caught:  # a failed task is ended and reported, the caller goes on
            status, detail = "error", describe(caught)[:DETAIL_LIMIT]
            error = detail
        finally:
            try:
                await self.post(
                    f"/agents/{identity}/tasks/{task_id}/end",
                    task_token,
                    {"status": status, "detail": detail},
                )
            except GatewayTaskError as ending:
                if error is None and status == "ok":
                    error = f"the task could not be ended: {ending}"[:DETAIL_LIMIT]
        return TaskRun(task_id, identity, result, error)

    async def post(self, path: str, token: str, body: dict[str, Any]) -> dict[str, Any]:
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http:
            response = await http.post(f"{self._base}{path}", json=body)
        if response.status_code >= 300:
            raise GatewayTaskError(path, response.status_code, response.text)
        decoded = response.json()
        if not isinstance(decoded, dict):
            raise GatewayTaskError(path, response.status_code, "the answer is not a JSON object")
        return decoded


def describe(error: BaseException) -> str:
    """An exception as one line. A task group wraps what went wrong, so look inside it."""
    if isinstance(error, BaseExceptionGroup):
        return "; ".join(describe(inner) for inner in error.exceptions)
    return f"{type(error).__name__}: {error}"


def _ending(result: dict[str, Any] | None) -> tuple[str, str]:
    """The status and detail a finished task is ended with.

    An orchestrator's result (it has an `outcome`) is the detail, so the answer is in the ledger's
    `task_end`; only `error` ends the task as an error. Other agents end `ok` with no detail.
    """
    if result is None or "outcome" not in result:
        return "ok", ""
    status = "error" if result["outcome"] == "error" else "ok"
    return status, _detail(str(result["outcome"]), str(result.get("answer", "")))


RECORDED = "\n\nRecorded by the system:"


def _detail(outcome: str, answer: str) -> str:
    """The detail as JSON that always parses: a long answer is cut and says so, and the list of
    records the system wrote (the answer's tail) is kept."""
    base, mark, rest = answer.partition(RECORDED)
    tail = (mark + rest)[:260]
    cut = ""
    while True:
        text = json.dumps({"outcome": outcome, "answer": base + cut + tail}, sort_keys=True)
        if len(text) <= DETAIL_LIMIT or not base:
            return text[:DETAIL_LIMIT]
        base = base[: max(0, len(base) - max(20, len(text) - DETAIL_LIMIT))].rstrip()
        cut = " [...]"
