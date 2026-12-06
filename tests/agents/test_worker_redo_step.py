"""R5b: the redo worker runs the recorded plan step when the grant names one (D00-73)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from agents.context import Bound
from agents.worker import redo


class FakeRuntime:
    """A runtime whose gateway hands out one grant, then nothing; it records the agent it ran."""

    def __init__(self, grant: dict[str, Any]) -> None:
        self.grants = [grant]
        self.ran: list[Any] = []

    async def claim_redo(self) -> dict[str, Any] | None:
        return self.grants.pop() if self.grants else None

    async def run_granted(self, agent: Any, grant: dict[str, Any]) -> Any:
        self.ran.append(agent)

        return SimpleNamespace(task_id=str(grant["task_id"]), result={"status": "ok"})


def serve(grant: dict[str, Any], role: str = "approver") -> FakeRuntime:
    runtime = FakeRuntime(grant)
    answer = asyncio.run(redo(runtime, role, {"wait": 0.3, "linger": 0.1}))  # type: ignore[arg-type]
    assert answer["ok"] is True and answer["redone"][0]["task_id"] == grant["task_id"]
    return runtime


def test_a_grant_with_a_step_key_runs_that_step() -> None:
    runtime = serve({"task_id": "task-2", "step_key": "step:req-1:0"})
    (agent,) = runtime.ran
    assert isinstance(agent, Bound) and agent.step_key == "step:req-1:0"


def test_a_grant_without_a_step_key_runs_the_agent_as_it_is() -> None:
    runtime = serve({"task_id": "task-3"})
    (agent,) = runtime.ran
    assert not isinstance(agent, Bound)
