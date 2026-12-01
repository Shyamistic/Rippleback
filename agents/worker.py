"""The process inside an agent container: it runs one scripted agent, one task per request.

    python -m agents.worker serve     # the container's main process: stays up, holds nothing
    python -m agents.worker run       # started with `docker exec -i`; reads JSON lines on stdin

The container's environment names its identity (`RB_AGENT_ID`, `RB_AGENT_ROLE`) and the gateway
(`RB_GATEWAY_URL`). The agent token is not in the environment: whoever starts `run` sends it as
the first stdin line, `{"token": "..."}`, so a restarted container holds no credential until it
is given one. Each later line is a request, `{"op": "task"}` or `{"op": "stop"}`; every request is
answered with one JSON line, `{"ok": true, "task_id": ..., "result": ...}` or
`{"ok": false, "error": ...}`. The process reaches the gateway only, over MCP.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from .runtime.gateway_tasks import TaskRuntime

# The runner re-exports the agents; importing an agent module first is a circular import.
from .runtime.runner import (
    ApproverAgent,
    MatcherAgent,
    PaymentsAgent,
    ReconcilerReporterAgent,
    ScriptedAgent,
)

AGENTS: dict[str, type[Any]] = {
    "matcher": MatcherAgent,
    "approver": ApproverAgent,
    "payments": PaymentsAgent,
    "reconciler-reporter": ReconcilerReporterAgent,
}


def _say(value: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(value, sort_keys=True) + "\n")
    sys.stdout.flush()


async def run() -> int:
    agent_id = os.environ["RB_AGENT_ID"]
    role = os.environ["RB_AGENT_ROLE"]
    agent: ScriptedAgent = AGENTS[role]()
    loop = asyncio.get_running_loop()

    async def line() -> str:
        return await loop.run_in_executor(None, sys.stdin.readline)

    first = await line()
    if not first.strip():
        return 1
    runtime = TaskRuntime(os.environ["RB_GATEWAY_URL"], agent_id, role, json.loads(first)["token"])
    _say({"ok": True, "ready": agent_id})
    while raw := (await line()).strip():
        request = json.loads(raw)
        if request.get("op") == "stop":
            break
        try:
            execution = await runtime.run(agent)
            _say({"ok": True, "task_id": execution.task_id, "result": execution.result})
        except Exception as error:  # a failed task is reported, and the next request still runs
            _say({"ok": False, "error": f"{type(error).__name__}: {error}"[:500]})
    return 0


async def serve() -> None:
    while True:
        await asyncio.sleep(3600)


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
