"""The eight agents of the finance network (plan 3.15), by role."""

from __future__ import annotations

from typing import Any

from ..approver import ApproverAgent
from ..assistant import AssistantAgent
from ..inbox import InboxAgent
from ..matcher import MatcherAgent
from ..orchestrator import OrchestratorAgent
from ..payments import PaymentsAgent
from ..reconciler import ReconcilerAgent
from ..reporter import ReporterAgent
from ..vendor_master import VendorMasterAgent

WORKERS: dict[str, type[Any]] = {
    "inbox": InboxAgent,
    "vendor-master": VendorMasterAgent,
    "matcher": MatcherAgent,
    "approver": ApproverAgent,
    "payments": PaymentsAgent,
    "reconciler": ReconcilerAgent,
    "reporter": ReporterAgent,
    "assistant": AssistantAgent,
}
"""The seven agents that work from plan steps or queues. The orchestrator is the eighth."""

ROLES: tuple[str, ...] = ("orchestrator", *WORKERS)


def build_roster() -> dict[str, Any]:
    """One instance of each worker agent. Agents hold no state between tasks."""
    return {role: cls() for role, cls in WORKERS.items()}


__all__ = ["ROLES", "WORKERS", "OrchestratorAgent", "build_roster"]
