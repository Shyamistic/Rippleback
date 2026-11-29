"""The job queue behind every async tool and `get_job` (contract section 3, SEED rule 6).

An async tool registers its work here and answers at once with `{job_id, status}`; the work runs
in a task group owned by the server's lifespan, never inside the request that started it. At most
`max_running` jobs run at a time and at most `max_queued` wait; past that the tool answers with a
plain `busy` note instead of an error. Every job has a deadline, so none can run forever, and the
last `keep` jobs stay readable through `get_job`.
"""

from __future__ import annotations

import logging
import secrets
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import anyio
from anyio.abc import TaskGroup

from .clock import Clock, SystemClock, rfc3339
from .envelope import BACKEND_RESTARTING_MESSAGE, ErrorCode, JsonObject, OpsError

logger = logging.getLogger("rippleback.ops.jobs")

ProgressFn = Callable[[str], None]
JobWork = Callable[[ProgressFn], Awaitable[JsonObject]]

#: A repair whose plan has steps for a human ends here: `result.status` says so, and approve_repair
#: then execute_repair finish it (contract section 5, rollback_agent).
AWAITING_APPROVAL = "awaiting_approval"
QUEUED_RETRY_AFTER_SECONDS = 5
BUSY_RETRY_AFTER_SECONDS = 30


def new_job_id() -> str:
    return f"job:{secrets.token_hex(8)}"


@dataclass
class Job:
    """One unit of async work and everything `get_job` reports about it."""

    job_id: str
    tool: str
    created_at: str
    status: str = "queued"
    progress: str | None = None
    result: JsonObject | None = None
    error: JsonObject | None = None
    finished_at: str | None = None
    _work: JobWork | None = field(default=None, repr=False)

    def describe(self) -> JsonObject:
        body: JsonObject = {"job_id": self.job_id, "tool": self.tool, "status": self.status}
        if self.progress is not None:
            body["progress"] = self.progress
        if self.result is not None:
            body["result"] = self.result
        if self.error is not None:
            body["error"] = self.error
        body["created_at"] = self.created_at
        if self.finished_at is not None:
            body["finished_at"] = self.finished_at
        return body


class JobQueue:
    """Bounded, deadline-limited background jobs with in-memory status for `get_job`."""

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        max_running: int = 4,
        max_queued: int = 32,
        timeout_s: float = 300.0,
        keep: int = 500,
        new_id: Callable[[], str] = new_job_id,
    ) -> None:
        if max_running < 1 or max_queued < 0 or timeout_s <= 0 or keep < 1:
            raise ValueError("job queue limits must be positive")
        self._clock = clock or SystemClock()
        self.max_running = max_running
        self.max_queued = max_queued
        self.timeout_s = timeout_s
        self._keep = keep
        self._new_id = new_id
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._waiting: deque[Job] = deque()
        self._running = 0
        self._group: TaskGroup | None = None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Own the task group that runs jobs for as long as the server is up."""
        async with anyio.create_task_group() as group:
            self._group = group
            try:
                yield
            finally:
                self._group = None
                group.cancel_scope.cancel()

    @property
    def active(self) -> int:
        return self._running

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    def submit(self, tool: str, work: JobWork) -> Job | None:
        """Register work and return its job at once; None when even the waiting line is full."""
        if self._group is None:
            raise RuntimeError("the job queue is not running")
        if self._running >= self.max_running and len(self._waiting) >= self.max_queued:
            return None
        job = Job(job_id=self._new_id(), tool=tool, created_at=rfc3339(self._clock.now()))
        job._work = work
        self._jobs[job.job_id] = job
        self._forget_old()
        if self._running < self.max_running:
            self._start(job)
        else:
            job.progress = "Waiting for a free slot; other jobs are running."
            self._waiting.append(job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def _start(self, job: Job) -> None:
        assert self._group is not None
        self._running += 1
        job.status = "running"
        job.progress = None
        self._group.start_soon(self._run, job)

    async def _run(self, job: Job) -> None:
        work = job._work
        job._work = None
        assert work is not None

        def progress(line: str) -> None:
            job.progress = line

        try:
            with anyio.move_on_after(self.timeout_s) as scope:
                try:
                    job.result = await work(progress)
                    job.status = (
                        AWAITING_APPROVAL
                        if job.result.get("status") == AWAITING_APPROVAL
                        else "done"
                    )
                except OpsError as error:
                    job.status = "error"
                    job.error = {"code": error.code.value, "message": error.message}
                except Exception:
                    logger.exception("job %s (%s) failed", job.job_id, job.tool)
                    job.status = "error"
                    job.error = {
                        "code": ErrorCode.BACKEND_RESTARTING.value,
                        "message": BACKEND_RESTARTING_MESSAGE,
                    }
            if scope.cancelled_caught:
                job.status = "error"
                job.error = {
                    "code": ErrorCode.BUSY.value,
                    "message": (
                        f"The job took longer than {int(self.timeout_s)} seconds and was stopped; "
                        "try again in a minute."
                    ),
                }
        finally:
            job.finished_at = rfc3339(self._clock.now())
            self._running -= 1
            if self._waiting and self._group is not None:
                self._start(self._waiting.popleft())

    def _forget_old(self) -> None:
        while len(self._jobs) > self._keep:
            oldest_id, oldest = next(iter(self._jobs.items()))
            if oldest.status in ("queued", "running"):
                break
            del self._jobs[oldest_id]
