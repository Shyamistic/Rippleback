"""Run the four W05 agents over the demo workload, one invoice at a time, and honour quarantine.

The pipeline is matcher, approver, payments, reconciler-reporter. Each agent claims its own queue
in invoice order, so an agent can run its next task only when the stage before it has finished
that invoice. A quarantined agent starts no task; its ready tasks wait as `paused_tasks` and the
other agents keep working until they run out of input. One task runs at a time, each in a fresh
W05 runtime context, which keeps attribution exact. A continuous loop releases one more invoice
every `interval_s` seconds so a judge connecting at any time sees live activity.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

import anyio

from agents.approver import ApproverAgent
from agents.matcher import MatcherAgent
from agents.payments import PaymentsAgent
from agents.reconciler_reporter import ReconcilerReporterAgent
from agents.runtime import GatewayConnection, GatewayToolError
from agents.runtime.runner import ScriptedAgent

from ..clock import Clock, rfc3339
from ..envelope import JsonObject
from .recorder import Caller, RecordingGateway, plain_code, safe
from .session import run_agent

logger = logging.getLogger("rippleback.ops.slice")

PIPELINE: Final[tuple[tuple[str, Callable[[], ScriptedAgent]], ...]] = (
    ("matcher", MatcherAgent),
    ("approver", ApproverAgent),
    ("payments", PaymentsAgent),
    ("reconciler-reporter", ReconcilerReporterAgent),
)
AGENT_IDS: Final = tuple(agent_id for agent_id, _ in PIPELINE)
TASK_TIMEOUT_S: Final = 30.0


def config_version(agent_id: str) -> str:
    return f"{agent_id}.v1"


@dataclass
class TaskRecord:
    task_id: str
    agent_id: str
    invoice_key: str
    status: str = "running"
    started_at: str | None = None
    finished_at: str | None = None
    outputs: JsonObject | None = None
    error: str | None = None


@dataclass
class Hold:
    since: str
    since_seq: int
    reason_given: bool


@dataclass
class PipelineState:
    released: int = 0
    claimed: dict[str, int] = field(default_factory=lambda: dict.fromkeys(AGENT_IDS, 0))
    done: dict[str, int] = field(default_factory=lambda: dict.fromkeys(AGENT_IDS, 0))
    failed: dict[str, int] = field(default_factory=lambda: dict.fromkeys(AGENT_IDS, 0))
    blocked: set[str] = field(default_factory=set)
    holds: dict[str, Hold] = field(default_factory=dict)


class SliceDriver:
    def __init__(
        self,
        gateway: RecordingGateway,
        connection: GatewayConnection,
        invoice_keys: tuple[str, ...],
        clock: Clock,
    ) -> None:
        self._gateway = gateway
        self._connection = connection
        self._clock = clock
        self.invoice_keys = invoice_keys
        self.state = PipelineState()
        self.tasks: dict[str, TaskRecord] = {}
        self.running_task: str | None = None
        self._lock = anyio.Lock()
        self._wake = anyio.Event()

    # Read models.

    def task_id(self, agent_id: str, index: int) -> str:
        return f"{agent_id}.{self.invoice_keys[index].split(':', 1)[1]}"

    def _upstream(self, stage: int) -> int:
        if stage == 0:
            return min(self.state.released, len(self.invoice_keys))
        return self.state.done[AGENT_IDS[stage - 1]]

    def pending(self, agent_id: str) -> list[str]:
        """Ready tasks this agent has not started: its backlog, held while it is quarantined."""
        if agent_id in self.state.blocked:
            return []
        stage = AGENT_IDS.index(agent_id)
        start, end = self.state.claimed[agent_id], self._upstream(stage)
        return [self.task_id(agent_id, index) for index in range(start, end)]

    def queued_task(self, task_id: str) -> str | None:
        """The agent whose backlog holds `task_id`, if it is waiting to run."""
        for agent_id in AGENT_IDS:
            if task_id in self.pending(agent_id):
                return agent_id
        return None

    @property
    def finished(self) -> bool:
        return self.state.done[AGENT_IDS[-1]] >= len(self.invoice_keys)

    # Control.

    def quarantine(self, agent_id: str, *, since_seq: int, reason_given: bool) -> bool:
        if agent_id in self.state.holds:
            return False
        now = rfc3339(self._clock.now())
        self.state.holds[agent_id] = Hold(since=now, since_seq=since_seq, reason_given=reason_given)
        return True

    def release(self, agent_id: str) -> bool:
        if self.state.holds.pop(agent_id, None) is None:
            return False
        self._wake.set()
        return True

    def release_invoices(self, count: int) -> None:
        self.state.released = min(len(self.invoice_keys), self.state.released + count)

    async def run_ready(self) -> int:
        """Run every task that can run now, invoice by invoice. Returns how many ran."""
        ran = 0
        async with self._lock:
            progressed = True
            while progressed:
                progressed = False
                for stage, (agent_id, make_agent) in enumerate(PIPELINE):
                    if self._runnable(stage):
                        await self._run_one(stage, agent_id, make_agent)
                        ran += 1
                        progressed = True
        return ran

    async def run_forever(self, interval_s: float) -> None:
        """Release one invoice per interval and run what becomes ready, until every invoice is
        done. A release from quarantine wakes it early."""
        next_release = time.monotonic() + interval_s
        while True:
            await self.run_ready()
            if self.finished:
                return
            self._wake = anyio.Event()
            with anyio.move_on_after(max(0.0, next_release - time.monotonic())):
                await self._wake.wait()
            if time.monotonic() >= next_release:
                self.release_invoices(1)
                next_release = time.monotonic() + interval_s

    def _runnable(self, stage: int) -> bool:
        agent_id = AGENT_IDS[stage]
        if agent_id in self.state.holds or agent_id in self.state.blocked:
            return False
        return self.state.claimed[agent_id] < self._upstream(stage)

    async def _run_one(
        self, stage: int, agent_id: str, make_agent: Callable[[], ScriptedAgent]
    ) -> None:
        index = self.state.claimed[agent_id]
        self.state.claimed[agent_id] += 1
        task_id = self.task_id(agent_id, index)
        record = TaskRecord(task_id, agent_id, self.invoice_keys[index])
        record.started_at = rfc3339(self._clock.now())
        self.tasks[task_id] = record
        caller = Caller(agent_id, task_id)
        log = self._gateway.log
        log.task_start(caller, config_version(agent_id))
        self._gateway.caller = caller
        self.running_task = task_id
        status, code = "ok", None
        try:
            with anyio.fail_after(TASK_TIMEOUT_S):
                result = await run_agent(self._connection, task_id, agent_id, make_agent())
            record.outputs = {key: _output(value) for key, value in result.items()}
        except GatewayToolError as error:
            status, code = "error", plain_code(error.code)
        except TimeoutError:
            status, code = "error", "timeout"
        except anyio.get_cancelled_exc_class():
            status, code = "cancelled", "reset"
            raise
        except Exception:
            logger.exception("slice task %s failed", task_id)
            status, code = "error", "agent_check_failed"
        finally:
            self._gateway.caller = None
            self.running_task = None
            record.finished_at = rfc3339(self._clock.now())
            record.status = "done" if status == "ok" else status
            record.error = code
            if status == "ok":
                self.state.done[agent_id] += 1
            elif status == "error":
                self.state.failed[agent_id] += 1
                self.state.blocked.add(agent_id)
            log.task_end(caller, status, code)


def _output(value: object) -> object:
    if isinstance(value, bool | int):
        return value
    return safe(value)
