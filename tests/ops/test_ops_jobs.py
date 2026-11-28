"""Job queue tests: job ids at once, bounded concurrency, deadlines and plain errors."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from itertools import count

import anyio

from rippleback.ops.clock import ManualClock
from rippleback.ops.envelope import ErrorCode, JsonObject, OpsError
from rippleback.ops.idempotency import IdempotencyCache
from rippleback.ops.jobs import Job, JobQueue, ProgressFn


def _ids() -> Callable[[], str]:
    counter = count(1)
    return lambda: f"job:{next(counter):04d}"


async def _wait(job: Job, deadline_s: float = 5.0) -> None:
    start = time.monotonic()
    while job.status in ("queued", "running"):
        assert time.monotonic() - start < deadline_s, "job did not finish"
        await anyio.sleep(0.01)


def _work(
    result: JsonObject, gate: anyio.Event | None = None
) -> Callable[[ProgressFn], Awaitable[JsonObject]]:
    async def work(progress: ProgressFn) -> JsonObject:
        progress("working")
        if gate is not None:
            await gate.wait()
        return result

    return work


def test_submit_returns_a_job_id_at_once_and_get_job_reports_the_result() -> None:
    async def main() -> None:
        queue = JobQueue(clock=ManualClock(), new_id=_ids())
        async with queue.running():
            gate = anyio.Event()
            started = time.perf_counter()
            job = queue.submit("reset_demo_data", _work({"status": "ready"}, gate))
            assert job is not None
            assert time.perf_counter() - started < 0.1
            assert job.job_id == "job:0001"
            assert job.status == "running"
            gate.set()
            await _wait(job)
            assert queue.get("job:0001") is job
            assert job.describe() == {
                "job_id": "job:0001",
                "tool": "reset_demo_data",
                "status": "done",
                "progress": "working",
                "result": {"status": "ready"},
                "created_at": "2026-11-28T09:00:00.000Z",
                "finished_at": "2026-11-28T09:00:00.000Z",
            }

    anyio.run(main)


def test_concurrency_cap_queues_then_refuses_with_none() -> None:
    async def main() -> None:
        queue = JobQueue(max_running=1, max_queued=1, new_id=_ids())
        async with queue.running():
            gate = anyio.Event()
            first = queue.submit("a", _work({"n": 1}, gate))
            second = queue.submit("a", _work({"n": 2}))
            third = queue.submit("a", _work({"n": 3}))
            assert first is not None and second is not None
            assert first.status == "running"
            assert second.status == "queued"
            assert second.progress is not None and "Waiting" in second.progress
            assert third is None
            gate.set()
            await _wait(second)
            assert second.result == {"n": 2}

    anyio.run(main)


def test_a_job_past_its_deadline_is_stopped_with_a_plain_error() -> None:
    async def main() -> None:
        queue = JobQueue(timeout_s=0.05, new_id=_ids())
        async with queue.running():
            job = queue.submit("slow", _work({}, anyio.Event()))
            assert job is not None
            await _wait(job)
            assert job.status == "error"
            assert job.error is not None
            assert job.error["code"] == "busy"
            assert "try again" in job.error["message"]

    anyio.run(main)


def test_handled_and_unhandled_failures_become_plain_job_errors() -> None:
    async def refuse(progress: ProgressFn) -> JsonObject:
        raise OpsError(ErrorCode.NOT_FOUND, "No incident with id 'inc_9'.")

    async def crash(progress: ProgressFn) -> JsonObject:
        raise RuntimeError("internal detail that must not reach the judge")

    async def main() -> None:
        queue = JobQueue(new_id=_ids())
        async with queue.running():
            refused = queue.submit("x", refuse)
            crashed = queue.submit("x", crash)
            assert refused is not None and crashed is not None
            await _wait(refused)
            await _wait(crashed)
            assert refused.error == {"code": "not_found", "message": "No incident with id 'inc_9'."}
            assert crashed.error is not None
            assert crashed.error["code"] == "backend_restarting"
            assert "internal detail" not in str(crashed.describe())

    anyio.run(main)


def test_only_the_most_recent_jobs_are_kept() -> None:
    async def main() -> None:
        queue = JobQueue(keep=3, new_id=_ids())
        async with queue.running():
            jobs = [queue.submit("x", _work({"n": n})) for n in range(5)]
            for job in jobs:
                assert job is not None
                await _wait(job)
            queue.submit("x", _work({"n": 5}))
            assert queue.get("job:0001") is None
            assert queue.get("job:0006") is not None

    anyio.run(main)


def test_idempotency_key_runs_the_action_once() -> None:
    calls: list[str] = []

    async def action() -> JsonObject:
        calls.append("acted")
        return {"state": "quarantined"}

    async def main() -> None:
        cache = IdempotencyCache()
        first = await cache.run("quarantine_agent", "k1", action)
        second = await cache.run("quarantine_agent", "k1", action)
        other_tool = await cache.run("release_agent", "k1", action)
        no_key = await cache.run("quarantine_agent", None, action)
        assert first == second == other_tool == no_key == {"state": "quarantined"}

    anyio.run(main)
    assert calls == ["acted", "acted", "acted"]
