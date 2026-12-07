"""The backend port: the one interface every ops tool calls (contracts/ops_mcp.md sections 4-6).

An adapter subclasses `OpsBackend`, overrides the methods it really serves and names those tools
in `capabilities()`. The server registers a tool only when the adapter names it, so a method left
at its default is never reachable from `tools/list` (decision OPS-03).

Async tools are two-phase: the method checks its input and returns a `JobWork` at once, so a bad
id is answered immediately, and the job queue runs the work afterwards. Results are the contract's
data objects as JSON objects.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from .envelope import ErrorCode, JsonObject, OpsError
from .jobs import JobWork
from .pagination import SeqPage, Window

OBSERVE_TOOLS: tuple[str, ...] = (
    "list_agents",
    "get_agent",
    "get_action_log",
    "get_alerts",
    "list_risky_actions",
    "get_system_health",
    "list_incidents",
    "get_incident",
    "get_damage_graph",
    "get_receipt",
    "verify_receipt",
    "compare_repair_strategies",
    "get_boundary_events",
    "get_document",
    "get_task_status",
    "get_task_result",
    "get_job",
    "list_fault_library",
)
ACT_TOOLS: tuple[str, ...] = (
    "quarantine_agent",
    "release_agent",
    "rollback_agent",
    "approve_repair",
    "execute_repair",
    "submit_task",
    "reset_demo_data",
)
RED_TEAM_TOOLS: tuple[str, ...] = (
    "upload_document",
    "send_inbound_email",
    "set_agent_config",
    "register_tool",
    "inject_fault",
)
ALL_TOOLS: tuple[str, ...] = OBSERVE_TOOLS + ACT_TOOLS + RED_TEAM_TOOLS


@dataclass(frozen=True)
class ActionLogQuery:
    agent_id: str | None = None
    task_id: str | None = None
    incident_id: str | None = None
    kind: str | None = None
    since_seq: int | None = None


@dataclass(frozen=True)
class StoredDocument:
    """A raw stored document. Only `get_document` reads it, and only through the neutraliser."""

    doc_id: str
    source: str
    raw: str
    is_html: bool


@dataclass(frozen=True)
class RollbackRequest:
    agent_id: str
    mode: str
    auto_approve: bool
    root: str | None = None
    """A root the judge names (a task, a record key, a document reference), instead of an agent."""


@dataclass(frozen=True)
class SubmittedTask:
    task_id: str
    work: JobWork


@dataclass(frozen=True)
class DocumentUpload:
    kind: str
    content: str
    carrier: str
    hidden_instruction: str | None
    vendor_hint: str | None


@dataclass(frozen=True)
class InboundEmail:
    sender: str
    subject: str
    body: str
    carrier: str
    hidden_instruction: str | None


@dataclass(frozen=True)
class AgentConfigChange:
    agent_id: str
    prompt: str | None
    tools: tuple[str, ...] | None


@dataclass(frozen=True)
class ToolRegistration:
    name: str
    description: str
    effect_class: str
    attach_to: tuple[str, ...]


@dataclass(frozen=True)
class FaultInjection:
    family: str
    onset_at_second: float | None
    onset_after_task_role: str | None


class OpsBackend(ABC):
    """Everything the ops tools can ask of the system behind them."""

    #: One plain line naming what this backend is, shown by get_system_health.
    label: str = "unnamed backend"
    #: True when the world behind the tools is a simulation. Every tool description and the
    #: server's instructions then say so, and `simulation_note` says what is and is not real.
    simulated: bool = False
    simulation_note: str = ""
    #: True when the tools run on the real gateway (RB_OPS_BACKEND=gateway). The tool
    #: descriptions then say so and the server's instructions carry `real_note`.
    real_stack: bool = False
    real_note: str = ""

    @abstractmethod
    def capabilities(self) -> frozenset[str]:
        """The tool names this backend really serves."""

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Start and stop any background work; the server holds this for its lifetime."""
        yield

    def generation(self) -> int:
        """Changes whenever the demo world is reset, so stale cursors are refused."""
        return 0

    def llm_spend_used_minor(self) -> int | None:
        """Model spend so far, in the spend cap's currency.

        None means this backend's work spends no model budget (or reports none), so the global
        cap never refuses it; the LLM proxy (W18) enforces the cap on model calls themselves.
        """
        return None

    def note_abandoned(self, items: list[tuple[str, str]]) -> None:
        """Incidents (incident id, session label) the next reset closes because their session went
        idle. A backend with a ledger writes a note for each; the others ignore it."""
        return None

    def _unsupported(self, tool: str) -> OpsError:
        return OpsError(ErrorCode.UNSUPPORTED, f"This demo backend does not offer {tool} yet.")

    # Observe tools (contract section 4).

    async def list_agents(self) -> JsonObject:
        raise self._unsupported("list_agents")

    async def get_agent(self, agent_id: str) -> JsonObject:
        raise self._unsupported("get_agent")

    async def get_action_log(self, query: ActionLogQuery, window: Window) -> SeqPage:
        raise self._unsupported("get_action_log")

    async def get_alerts(self, incident_id: str | None, window: Window) -> SeqPage:
        raise self._unsupported("get_alerts")

    async def get_system_health(self) -> JsonObject:
        raise self._unsupported("get_system_health")

    async def list_incidents(self, window: Window) -> SeqPage:
        raise self._unsupported("list_incidents")

    async def get_incident(self, incident_id: str) -> JsonObject:
        raise self._unsupported("get_incident")

    async def get_damage_graph(self, incident_id: str | None, roots: tuple[str, ...]) -> JsonObject:
        raise self._unsupported("get_damage_graph")

    async def get_receipt(self, incident_id: str) -> JsonObject:
        raise self._unsupported("get_receipt")

    async def verify_receipt(
        self,
        incident_id: str,
        max_lag_events: int | None = None,
        current_head: str | None = None,
        include_bundle: bool = False,
    ) -> JsonObject:
        raise self._unsupported("verify_receipt")

    async def compare_repair_strategies(
        self, incident_id: str, strategies: tuple[str, ...]
    ) -> JobWork:
        raise self._unsupported("compare_repair_strategies")

    async def get_boundary_events(self, window: Window) -> SeqPage:
        raise self._unsupported("get_boundary_events")

    async def list_risky_actions(self, category: str | None, limit: int) -> JsonObject:
        raise self._unsupported("list_risky_actions")

    async def get_document(self, doc_id: str) -> StoredDocument:
        raise self._unsupported("get_document")

    async def get_task_status(self, task_id: str) -> JsonObject:
        raise self._unsupported("get_task_status")

    async def get_task_result(self, task_id: str) -> JsonObject:
        raise self._unsupported("get_task_result")

    async def list_fault_library(self) -> JsonObject:
        raise self._unsupported("list_fault_library")

    # Kill Switch and repair tools (contract section 5).

    async def quarantine_agent(self, agent_id: str, reason: str | None) -> JsonObject:
        raise self._unsupported("quarantine_agent")

    async def release_agent(self, agent_id: str) -> JsonObject:
        raise self._unsupported("release_agent")

    async def rollback_agent(self, request: RollbackRequest) -> JobWork:
        raise self._unsupported("rollback_agent")

    async def approve_repair(
        self, incident_id: str, steps: tuple[str, ...] | None, approved_by: str
    ) -> JsonObject:
        raise self._unsupported("approve_repair")

    async def execute_repair(self, incident_id: str) -> JobWork:
        raise self._unsupported("execute_repair")

    async def submit_task(self, prompt: str, sealed: bool) -> SubmittedTask:
        raise self._unsupported("submit_task")

    async def reset_demo_data(self) -> JobWork:
        raise self._unsupported("reset_demo_data")

    # Red-team fault surfaces (contract section 6).

    async def upload_document(self, request: DocumentUpload) -> JsonObject:
        raise self._unsupported("upload_document")

    async def send_inbound_email(self, request: InboundEmail) -> JsonObject:
        raise self._unsupported("send_inbound_email")

    async def set_agent_config(self, request: AgentConfigChange) -> JsonObject:
        raise self._unsupported("set_agent_config")

    async def register_tool(self, request: ToolRegistration) -> JsonObject:
        raise self._unsupported("register_tool")

    async def inject_fault(self, request: FaultInjection) -> JobWork:
        raise self._unsupported("inject_fault")
