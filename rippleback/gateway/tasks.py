"""Tasks as the gateway sees them, and the small checks that keep the boundary honest.

A task is one unit of agent work with one fresh context (assumption A2). The gateway mints the
task id, records `task_start`, and hands the agent a task-scoped token; every call made with that
token is attributed to the task. MCP 2026-07-28 has no sessions, so the token is the only carrier.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from .sources import IdSource

MESSAGE_REF: Final = re.compile(r"^message:[A-Za-z0-9._-]{1,128}$")
TASK_REF: Final = re.compile(r"^task:[A-Za-z0-9._-]{1,128}$")
SHA256: Final = re.compile(r"^[0-9a-f]{64}$")


@dataclass(slots=True)
class TaskRecord:
    task_id: str
    agent_id: str
    role: str
    config_version: str
    context_id: str
    epoch: int
    open: bool = True


class TaskRegistry:
    def __init__(self, ids: IdSource) -> None:
        self._ids = ids
        self._tasks: dict[str, TaskRecord] = {}

    def mint(self) -> str:
        return self._ids.next("task")

    def create(
        self,
        agent_id: str,
        role: str,
        config_version: str,
        context_id: str,
        epoch: int,
        task_id: str | None = None,
    ) -> TaskRecord:
        record = TaskRecord(
            task_id or self.mint(), agent_id, role, config_version, context_id, epoch
        )
        if record.task_id in self._tasks:
            raise ValueError(f"task {record.task_id} already exists")
        self._tasks[record.task_id] = record
        return record

    def get(self, task_id: str) -> TaskRecord | None:
        return self._tasks.get(task_id)

    def open_for(self, agent_id: str) -> list[str]:
        return [t.task_id for t in self._tasks.values() if t.open and t.agent_id == agent_id]

    def counts(self) -> dict[str, int]:
        open_tasks = sum(1 for task in self._tasks.values() if task.open)
        return {"open": open_tasks, "total": len(self._tasks)}


class BypassLimiter:
    """At most `limit` logged attempts per key per window; the rest are counted, not logged.

    Without it, anyone who can reach the gateway could fill the append-only log with rejections.
    """

    def __init__(
        self, limit: int = 20, window_seconds: float = 60.0, now: Callable[[], float] | None = None
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._now = now or time.monotonic
        self._state: dict[tuple[str, ...], tuple[float, int, int]] = {}

    def admit(self, key: tuple[str, ...]) -> tuple[bool, int]:
        """Return (log this attempt, attempts suppressed in the previous window)."""
        now = self._now()
        start, count, suppressed = self._state.get(key, (now, 0, 0))
        carried = 0
        if now - start >= self._window:
            carried, start, count, suppressed = suppressed, now, 0, 0
        if count < self._limit:
            self._state[key] = (start, count + 1, suppressed)
            return True, carried
        self._state[key] = (start, count, suppressed + 1)
        return False, 0


class LatencyWindow:
    """The last `size` calls' total and gateway-only milliseconds, for the health panel."""

    def __init__(self, size: int = 2048) -> None:
        self._total: deque[float] = deque(maxlen=size)
        self._overhead: deque[float] = deque(maxlen=size)

    def add(self, total_ms: float, overhead_ms: float) -> None:
        self._total.append(total_ms)
        self._overhead.append(overhead_ms)

    @staticmethod
    def _pct(values: deque[float], q: float) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 3)

    def summary(self) -> dict[str, float | int | None]:
        return {
            "calls": len(self._total),
            "total_p50_ms": self._pct(self._total, 0.50),
            "total_p95_ms": self._pct(self._total, 0.95),
            "gateway_p50_ms": self._pct(self._overhead, 0.50),
            "gateway_p95_ms": self._pct(self._overhead, 0.95),
        }
