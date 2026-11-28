"""Sealed-prompt intake: work a judge or the harness submits for the agent network (plan 3.15).

A submitted prompt is stored as a content-addressed document and queued. An agent (the
orchestrator in W16) takes it by starting a task with `intake: true`; that task's `task_start`
carries the prompt's hash as `spec_hash`, which is how the log ties the work to its input. The
queue lives in memory until W16 decides where intake state belongs.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal

SealedStatus = Literal["queued", "running", "done", "error", "cancelled"]


@dataclass(slots=True)
class SealedTask:
    task_id: str
    spec_hash: str
    doc_id: str
    prompt: str
    sealed: bool
    status: SealedStatus = "queued"
    claimed_by: str | None = None

    def describe(self) -> dict[str, object]:
        return {
            "task_id": f"task:{self.task_id}",
            "status": self.status,
            "spec_hash": self.spec_hash,
            "doc_id": self.doc_id,
            "sealed": self.sealed,
            "claimed_by": self.claimed_by,
        }


class SealedIntake:
    def __init__(self) -> None:
        self._tasks: dict[str, SealedTask] = {}
        self._queue: deque[str] = deque()
        self._by_key: dict[str, str] = {}

    def submit(self, task: SealedTask, idempotency_key: str | None) -> SealedTask:
        """Queue a task; a repeated idempotency key returns the first submission."""
        if idempotency_key is not None and idempotency_key in self._by_key:
            return self._tasks[self._by_key[idempotency_key]]
        self._tasks[task.task_id] = task
        self._queue.append(task.task_id)
        if idempotency_key is not None:
            self._by_key[idempotency_key] = task.task_id
        return task

    def requeue(self, task: SealedTask) -> None:
        """Put a claimed task back at the head of the queue (its start was refused)."""
        task.status, task.claimed_by = "queued", None
        self._queue.appendleft(task.task_id)

    def claim(self, agent_id: str) -> SealedTask | None:
        while self._queue:
            task = self._tasks[self._queue.popleft()]
            if task.status == "queued":
                task.status, task.claimed_by = "running", agent_id
                return task
        return None

    def get(self, task_id: str) -> SealedTask | None:
        return self._tasks.get(task_id.removeprefix("task:"))

    def finish(self, task_id: str, status: SealedStatus) -> None:
        task = self._tasks.get(task_id)
        if task is not None:
            task.status = status

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for task in self._tasks.values():
            counts[task.status] = counts.get(task.status, 0) + 1
        return counts
