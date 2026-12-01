"""The invoice flow of the eight agents, one invoice at a time.

Per invoice the flow runs six tasks, each claiming the next item of its own queue: inbox reads the
document, matcher matches, approver approves, payments schedules the payout, reconciler books the
entries and reporter sends the report. The queues are seeded before the run; `eight_agent_queues`
derives them from a G1 workload, whose own queues are the four-agent slice's.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from .tasks import AgentTasks

FLOW_ROLES: tuple[str, ...] = ("inbox", "matcher", "approver", "payments", "reconciler", "reporter")


class _Item(Protocol):
    invoice_key: str


class _Workload(Protocol):
    @property
    def queues(self) -> Mapping[str, Any]: ...


def eight_agent_queues(workload: _Workload) -> dict[str, list[dict[str, str]]]:
    """Queue items for the six flow roles, in invoice order.

    The matcher, approver and payments queues are the workload's. Inbox, reconciler and reporter
    get items of their own, with ids that cannot collide with the original queues' ids.
    """
    queues: dict[str, list[dict[str, str]]] = {}
    for role in FLOW_ROLES:
        source = workload.queues.get(role)
        if source is not None:
            queues[role] = [
                {"item_id": item.item_id, "invoice_key": item.invoice_key} for item in source
            ]
            continue
        invoices = workload.queues["matcher"]
        queues[role] = [
            {
                "item_id": f"queue_item:{role}:{item.invoice_key.split(':', 1)[1]}",
                "invoice_key": item.invoice_key,
            }
            for item in invoices
        ]
    return queues


@dataclass
class FlowResult:
    tasks: int = 0
    failures: list[str] = field(default_factory=list)
    invoices: int = 0

    @property
    def failed(self) -> int:
        return len(self.failures)


async def run_invoice_flow(
    tasks: AgentTasks,
    roster: Mapping[str, Any],
    invoices: int,
    *,
    pace_s: float = 0.0,
    progress: Callable[[int, FlowResult], Awaitable[None]] | None = None,
) -> FlowResult:
    """Run `invoices` invoices through the six flow roles. A failed task is counted and the flow
    goes on to the next role, as a real operator's queue would; the failure text is kept."""
    result = FlowResult()
    for number in range(1, invoices + 1):
        for role in FLOW_ROLES:
            try:
                run = await tasks.run(role, roster[role])
            except Exception as error:
                result.tasks += 1
                result.failures.append(
                    f"invoice {number} {role}: {type(error).__name__}: {error}"[:300]
                )
                continue
            assert run is not None
            result.tasks += 1
            if run.error is not None:
                result.failures.append(f"invoice {number} {role}: {run.error}"[:300])
        result.invoices = number
        if progress is not None:
            await progress(number, result)
        if pace_s > 0:
            await asyncio.sleep(pace_s)
    return result
