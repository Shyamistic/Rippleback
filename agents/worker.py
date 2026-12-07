"""The process inside an agent container: it runs one agent, one task per request.

    python -m agents.worker serve     # the container's main process: stays up, holds nothing
    python -m agents.worker run       # started with `docker exec -i`; reads JSON lines on stdin

The container's environment names its identity (`RB_AGENT_ID`, `RB_AGENT_ROLE`), the gateway
(`RB_GATEWAY_URL`), the mode (`RB_AGENT_MODE`: scripted, l1 or l2) and the LLM proxy
(`RB_LLMPROXY_URL`). The agent token is not in the environment: whoever starts `run` sends it as
the first stdin line, `{"token": "..."}`, so a restarted container holds no credential until it
is given one. Each later line is a request; every request is answered with one JSON line,
`{"ok": true, "task_id": ..., "result": ...}` or `{"ok": false, "error": ...}`:

- `{"op": "task"}`: take the next item of the agent's queue.
- `{"op": "task", "step_key": "plan.<task>.<n>"}`: work the plan step the orchestrator wrote.
- `{"op": "intake"}` (orchestrator): take the next sealed prompt. The orchestrator cannot start
  other agents' tasks, so for each plan step it writes `{"dispatch": {"role", "step_key"}}` and
  waits for the harness to answer `{"dispatched": {"task_id", "error"}}` on stdin.
- `{"op": "stop"}`.

The process reaches the gateway (over MCP) and the LLM proxy, and nothing else.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from .context import Bound, NetworkSettings
from .faults import LeakyInboxAgent
from .network.roster import WORKERS
from .network.tasks import AgentTasks
from .orchestrator import Dispatched, OrchestratorAgent

# The runner re-exports the agents; importing an agent module first is a circular import.
from .runtime.gateway_tasks import TaskRuntime
from .runtime.runner import ReconcilerReporterAgent

# The four-agent slice (harness.stack.local runs these in order, one task each per invoice).
AGENTS: dict[str, type[Any]] = {
    "matcher": WORKERS["matcher"],
    "approver": WORKERS["approver"],
    "payments": WORKERS["payments"],
    "reconciler-reporter": ReconcilerReporterAgent,
}
# Every role a container can run: the four above and the eight-agent network's.
ROLE_AGENTS: dict[str, type[Any]] = {**WORKERS, **AGENTS}

REDO_POLL_S = 2.0  # idle wait between asks for a redo grant (was 0.2: too much CPU on a 4 GB VM)
HEARTBEAT = Path("/tmp/rb-heartbeat")  # touched by `serve`; the compose health check reads its age
HEARTBEAT_EVERY_S = 30.0
if os.environ.get("RB_AGENT_FAULT") == "carry_context":  # seeded fault, hygiene acceptance
    ROLE_AGENTS["inbox"] = LeakyInboxAgent


def _say(value: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(value, sort_keys=True) + "\n")
    sys.stdout.flush()


class Renewing:
    """The agent's token, renewed through the gateway before it ages out (15 minutes)."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.fresh = True
        self.tasks: AgentTasks | None = None

    async def __call__(self, agent_id: str, role: str) -> str:
        if self.fresh:
            self.fresh = False
            return self.token
        assert self.tasks is not None
        answer = await self.tasks.post(f"/agents/{agent_id}/token", self.token, {})
        self.token = str(answer["token"])
        return self.token


async def run() -> int:
    agent_id = os.environ["RB_AGENT_ID"]
    role = os.environ["RB_AGENT_ROLE"]
    loop = asyncio.get_running_loop()

    async def line() -> str:
        return await loop.run_in_executor(None, sys.stdin.readline)

    first = await line()
    if not first.strip():
        return 1
    renewing = Renewing(json.loads(first)["token"])
    tasks = AgentTasks(os.environ["RB_GATEWAY_URL"], renewing, NetworkSettings.from_env())
    renewing.tasks = tasks

    async def dispatch(target: str, step_key: str) -> Dispatched:
        _say({"dispatch": {"role": target, "step_key": step_key}})
        reply = json.loads(await line()).get("dispatched", {})
        return Dispatched(reply.get("task_id"), reply.get("error"))

    _say({"ok": True, "ready": agent_id})
    while raw := (await line()).strip():
        request = json.loads(raw)
        if request.get("op") == "stop":
            break
        if request.get("op") == "redo":
            token = await renewing(agent_id, role)
            runtime = TaskRuntime(os.environ["RB_GATEWAY_URL"], agent_id, role, token)
            _say(await redo(runtime, role, request))
            continue
        try:
            if request.get("op") == "intake":
                agent: Any = OrchestratorAgent(dispatch)
            else:
                agent = ROLE_AGENTS[role]()
            done = await tasks.run(
                role,
                agent,
                agent_id=agent_id,
                step_key=request.get("step_key"),
                intake=request.get("op") == "intake",
            )
            if done is None:
                _say({"ok": True, "task_id": None})
            elif done.error is not None:
                _say({"ok": False, "task_id": done.task_id, "error": done.error[:500]})
            else:
                _say({"ok": True, "task_id": done.task_id, "result": done.result})
        except Exception as error:  # a failed task is reported, and the next request still runs
            _say({"ok": False, "error": f"{type(error).__name__}: {error}"[:500]})
    return 0


def _describe(error: BaseException) -> str:
    """The error, with the errors inside an exception group spelled out."""
    if isinstance(error, BaseExceptionGroup):
        return "; ".join(_describe(inner) for inner in error.exceptions)
    return f"{type(error).__name__}: {error}"


async def redo(runtime: TaskRuntime, role: str, request: dict[str, Any]) -> dict[str, Any]:
    """Run the redo tasks the repair service queues for this agent, concurrently.

    The redo of several tasks is served together, in order of their original positions, so each
    redo task needs its own session at the same time (`repair.containers`). The worker polls for
    grants for `wait` seconds, and for `linger` seconds after the last one it started.
    """
    wait, linger = float(request.get("wait", 30)), float(request.get("linger", 3))
    running: list[asyncio.Task[Any]] = []
    done: list[dict[str, Any]] = []
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline or any(not task.done() for task in running):
        grant = await runtime.claim_redo()
        if grant is None:
            await asyncio.sleep(REDO_POLL_S)
            continue
        agent: Any = ROLE_AGENTS[role]()
        if grant.get("step_key"):  # a plan-step task: run the same step again (D00-73)
            agent = Bound(agent, NetworkSettings.from_env(), step_key=str(grant["step_key"]))
        running.append(asyncio.create_task(runtime.run_granted(agent, grant)))
        deadline = time.monotonic() + linger  # idle for `linger` after the latest redo task
    for task in running:
        try:
            execution = task.result()
            done.append({"task_id": execution.task_id, "result": execution.result})
        except Exception as error:  # the redo task ended as an error; the repair sees it
            done.append({"error": _describe(error)[:600]})
    return {"ok": True, "redone": done}


async def serve() -> None:
    while True:
        with contextlib.suppress(OSError):  # a read-only /tmp must not stop the worker
            HEARTBEAT.touch()  # the container's health check reads this file's age
        await asyncio.sleep(HEARTBEAT_EVERY_S)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if mode == "serve":
        asyncio.run(serve())
    elif mode == "run":
        sys.exit(asyncio.run(run()))
    else:
        sys.exit(f"unknown mode {mode!r}")


if __name__ == "__main__":
    main()
