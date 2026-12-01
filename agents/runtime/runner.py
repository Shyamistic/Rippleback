"""Run the four-agent G1 slice with one fresh MCP context per task."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from ..approver import ApproverAgent
from ..matcher import MatcherAgent
from ..payments import PaymentsAgent
from ..reconciler_reporter import ReconcilerReporterAgent
from .client import GatewayConnection, GatewaySession
from .task import TaskContext

if TYPE_CHECKING:  # the agent image carries no harness; only the fake-gateway run needs it
    from harness.generators.g1 import G1Workload


class ScriptedAgent(Protocol):
    async def run(self, context: TaskContext) -> dict[str, Any]: ...


@dataclass(frozen=True)
class TaskExecution:
    task_id: str
    role: str
    result: dict[str, Any]


@dataclass(frozen=True)
class FinanceRunResult:
    """Task-level evidence returned by a complete finance run."""

    executions: tuple[TaskExecution, ...]

    @property
    def task_count(self) -> int:
        return len(self.executions)


class AgentRuntime:
    """Construct a new gateway session for every task invocation."""

    def __init__(self, connection: GatewayConnection) -> None:
        self._connection = connection

    async def run_task(self, task_id: str, role: str, agent: ScriptedAgent) -> TaskExecution:
        async with GatewaySession(self._connection) as gateway:
            context = TaskContext(
                task_id=task_id,
                role=role,
                context_id=f"context:{task_id}",
                gateway=gateway,
            )
            result = await agent.run(context)
        return TaskExecution(task_id=task_id, role=role, result=result)


async def run_finance_workload(
    workload: G1Workload,
    connection: GatewayConnection,
) -> FinanceRunResult:
    """Run matcher, approver, payments and reconciler-reporter for every invoice."""
    runtime = AgentRuntime(connection)
    agents: tuple[tuple[str, ScriptedAgent], ...] = (
        ("matcher", MatcherAgent()),
        ("approver", ApproverAgent()),
        ("payments", PaymentsAgent()),
        ("reconciler-reporter", ReconcilerReporterAgent()),
    )
    executions: list[TaskExecution] = []
    for invoice_index in range(workload.config.invoices):
        ordinal = invoice_index + 1
        for role, agent in agents:
            task_id = f"{role}#invoice_{ordinal}"
            executions.append(await runtime.run_task(task_id, role, agent))
    return FinanceRunResult(tuple(executions))


def run_finance_workload_sync(
    workload: G1Workload,
    connection: GatewayConnection,
) -> FinanceRunResult:
    """Synchronous entry point for harness scripts."""
    return asyncio.run(run_finance_workload(workload, connection))
