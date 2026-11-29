"""Agent programs, their sessions and the transcript repair redoes them from.

A scripted agent is a deterministic function of what its tool calls return. `TaskBook` keeps, for
each task the gateway ran, that function (the `program`) and the calls it made with the answers it
got (the transcript). A redo needs both: strategy.md rule 7 rebuilds the task's state at `from_seq`
by replaying the logged calls before it, and runs the program live from there. The log itself holds
only hashes of results, so the replayed answers come from the transcript.

A `Session` is the one handle a program uses to reach tools. In the original run it forwards to the
gateway (`LiveSession`); in a redo the scheduler gives it a different one (`repair.redo`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import mcp_types as types

PROTOCOL = "2026-07-28"


@dataclass(frozen=True, slots=True)
class Reply:
    """What a tool call answered, as an agent sees it (the Rippleback block is already stripped)."""

    ok: bool
    data: dict[str, Any]
    code: str | None = None

    @classmethod
    def of(cls, result: types.CallToolResult) -> Reply:
        data = result.structured_content if isinstance(result.structured_content, dict) else {}
        code = str(data.get("error")) if result.is_error else None
        return cls(not result.is_error, dict(data), code)


class Session(Protocol):
    """The tool handle of one task."""

    task_id: str
    agent_id: str

    async def call(self, tool: str, **arguments: object) -> Reply: ...


Program = Callable[[Session], Awaitable[None]]


@dataclass(slots=True)
class CallRecord:
    """One tool call of a task: what was asked, what came back, and where it sits in the log."""

    tool: str
    arguments: dict[str, object]
    reply: Reply
    first_seq: int  # the seq of its `tool_call` event
    last_seq: int  # the seq of its `tool_result` event


@dataclass(slots=True)
class TaskRun:
    """A task the gateway ran: who, with which program, and what its calls returned."""

    task_id: str
    agent_id: str
    role: str
    program: Program
    calls: list[CallRecord] = field(default_factory=list)
    epoch: int = 0
    redo_of: str | None = None
    config_version: str = "unversioned"

    def suffix_start(self, from_seq: int) -> int:
        """Index of the first call whose events reach `from_seq`: the call that carries the
        tainted input (a `read` sits inside its call group), or the first call at or after it."""
        for index, call in enumerate(self.calls):
            if call.last_seq >= from_seq:
                return index
        return len(self.calls)


class TaskBook:
    """Every task the world ran, by task id."""

    def __init__(self) -> None:
        self.runs: dict[str, TaskRun] = {}

    def add(self, run: TaskRun) -> None:
        self.runs[run.task_id] = run

    def get(self, task_id: str) -> TaskRun:
        return self.runs[task_id]
