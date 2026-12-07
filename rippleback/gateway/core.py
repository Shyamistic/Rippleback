"""The gateway core: state and one call path shared by every transport (plan 3.1, 3.2, 3.6).

The MCP server, the agent HTTP endpoints, the control API and sim mode all go through
`GatewayCore`. It owns the task registry, the tokens, the commit lock and the ledger append. The
per-call path is in pipeline.py. The repair-role check (D00-59) is the first hook of the policy
chain. Containment (W07, `rippleback.contain`) is the second; it logs fence growth from the
after-append hook and takes `commit_lock` to install a fence. The monitor (W14) plugs in as the
`policy` hook.

The gateway fails closed: once the ledger refuses an append, no further call is served, because a
result the log does not record would break assumption A1.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anyio
import anyio.to_thread
import mcp_types as types

from rippleback.contain.service import Containment

from . import events
from .approvals import Approvals
from .canonical import json_hash, sha256_hex
from .errors import RETRYABLE, ErrorCode, error_payload, error_result
from .events import DocumentStore, EventRefLike, LedgerWriter, PendingEvent
from .implicit import ImplicitSessions
from .intake import SealedIntake, SealedTask
from .pipeline import CallPipeline
from .policy import (
    Action,
    AllowAll,
    Decision,
    PolicyChain,
    PolicyHook,
    TaskView,
    refusal_code,
)
from .registry import ToolRegistry
from .repair_role import RepairRolePolicy
from .sources import Clock, IdSource, rfc3339
from .tasks import BypassLimiter, LatencyWindow, TaskRecord, TaskRegistry
from .tokens import MAX_LIFETIME_SECONDS, AgentIdentity, IssuedToken, TokenService
from .upstream import UpstreamPool

logger = logging.getLogger(__name__)


class LedgerUnavailable(Exception):
    """The ledger refused an append; the gateway stops serving calls."""


class TaskRefused(Exception):
    """The policy hook refused to open a task; nothing was appended."""

    def __init__(self, decision: Decision) -> None:
        super().__init__(decision.reason or f"task start refused ({decision.action.value})")
        self.decision = decision
        self.code = refusal_code(decision)

    @property
    def http_status(self) -> int:
        """409 for a retryable refusal (RB_FENCED, RB_HELD), 403 otherwise."""
        return 409 if self.code in RETRYABLE else 403

    def payload(self) -> dict[str, object]:
        return error_payload(self.code, str(self))


def _why(decision: Decision) -> dict[str, object]:
    return {"action": decision.action.value, "reason": decision.reason}


@dataclass(frozen=True, slots=True)
class TaskGrant:
    task_id: str
    token: str
    expires_at: int
    context_id: str
    config_version: str
    epoch: int
    prompt: str | None = None


@dataclass(slots=True)
class AgentInfo:
    agent_id: str
    role: str
    config_version: str | None = None
    last_action_seq: int | None = None
    prompt: str = ""
    tools: tuple[str, ...] = ()
    model_id: str = "unspecified"


@dataclass(frozen=True, slots=True)
class ConfigChange:
    config_version: str
    agent_id: str
    prompt_hash: str
    tools_hash: str
    model_id: str


class GatewayCore:
    def __init__(
        self,
        *,
        gateway_id: str,
        tokens: TokenService,
        registry: ToolRegistry,
        upstreams: UpstreamPool,
        ledger: LedgerWriter,
        documents: DocumentStore,
        clock: Clock,
        ids: IdSource,
        policy: PolicyHook | None = None,
        ledger_blocking: bool = False,
        default_config_version: str = "unversioned",
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.gateway_id = gateway_id
        self.tokens, self.registry, self.upstreams = tokens, registry, upstreams
        self.ledger, self.documents = ledger, documents
        self.commit_lock = anyio.Lock()
        self.containment = Containment(self)
        self.policy: PolicyHook = PolicyChain(
            [RepairRolePolicy(), self.containment.policy, policy or AllowAll()]
        )
        self.tasks = TaskRegistry(ids)
        self.intake = SealedIntake()
        self.implicit = ImplicitSessions(self, clock)
        self.approvals = Approvals(self)
        self.latency = LatencyWindow()
        self.agents: dict[str, AgentInfo] = {}
        self.on_release: list[Callable[[str], None]] = []  # told when an agent is released
        self.review: Any = None  # the monitor's model reviewer when RB_LLM_MONITOR is on (R14)
        self.timer = timer
        # Repair on containers (rippleback.repair.containers): the journal records each committed
        # call, the router answers the calls of a redone task, and `redo_grants` holds the redo
        # tasks an agent's container has not claimed yet. All three stay unset in the sim.
        self.call_journal: Any = None
        self.call_router: Any = None
        self.redo_grants: dict[str, deque[dict[str, Any]]] = {}
        self._redo_of: dict[str, str] = {}
        self.task_status: dict[str, str] = {}
        """How each ended task ended (`ok`, `error`, `cancelled`); repair reads it."""
        self._clock, self._ids = clock, ids
        self._ledger_blocking = ledger_blocking
        self._ledger_ok = True
        self._default_config = default_config_version
        self._bypass = BypassLimiter()
        self._appended: deque[tuple[float, int]] = deque(maxlen=4096)
        self._pipeline = CallPipeline(self)

    def mint(self, prefix: str) -> str:
        return self._ids.next(prefix)

    def now_ts(self) -> str:
        """The `ts` the next appended group gets (read from the injectable clock)."""
        return rfc3339(self._clock.now())

    @asynccontextmanager
    async def running(self) -> AsyncIterator[GatewayCore]:
        """Connect to the tool servers, register their tools, and keep them open."""
        async with self.upstreams.running():
            await self.upstreams.start(self.registry)
            yield self

    # ----- agents, tokens and tasks ------------------------------------------------------------

    def _agent(self, agent_id: str, role: str) -> AgentInfo:
        info = self.agents.get(agent_id)
        if info is None:
            info = self.agents[agent_id] = AgentInfo(agent_id, role)
        return info

    def note_action(self, agent_id: str, role: str, seq: int) -> None:
        self._agent(agent_id, role).last_action_seq = seq

    def issue_agent_token(
        self, agent_id: str, role: str, ttl_seconds: int | None = None, *, implicit: bool = False
    ) -> IssuedToken:
        ttl = ttl_seconds or MAX_LIFETIME_SECONDS
        issued = self.tokens.issue(agent_id, role, ttl_seconds=ttl, implicit=implicit)
        self._agent(agent_id, role).role = role
        return issued

    def refresh_token(self, identity: AgentIdentity) -> IssuedToken:
        return self.tokens.issue(
            identity.agent_id, identity.role, task_id=identity.task_id, implicit=identity.implicit
        )

    async def start_task(
        self,
        agent_id: str,
        role: str,
        *,
        parent_message: str | None = None,
        redo_of: str | None = None,
        spec_hash: str | None = None,
        context_id: str | None = None,
        config_version: str | None = None,
        epoch: int = 0,
        ttl_seconds: int | None = None,
        intake: bool = False,
        mode: str | None = None,
    ) -> TaskGrant | None:
        """Open a task and return its token. With `intake`, take the next sealed prompt, or None."""
        info = self._agent(agent_id, role)
        sealed: SealedTask | None = None
        if intake:
            sealed = self.intake.claim(agent_id)
            if sealed is None:
                return None
            spec_hash = sealed.spec_hash
        version = config_version or info.config_version or self._default_config
        context = context_id or self.mint("ctx")
        task_id = sealed.task_id if sealed else self.tasks.mint()
        view = TaskView(
            task_id, agent_id, role, epoch, version, context, parent_message, redo_of, spec_hash
        )
        payload = events.task_start(
            task_id=task_id,
            role=role,
            config_version=version,
            context_id=context,
            parent_message=parent_message,
            redo_of=redo_of,
            spec_hash=spec_hash,
            mode=mode,
        )
        async with self.commit_lock:
            decision = await self.policy.start(view)
            if decision.action is not Action.ALLOW:
                if decision.action is Action.QUARANTINE:
                    self.tokens.suspend(agent_id)
                if sealed is not None:
                    self.intake.requeue(sealed)
                logger.warning("task start refused", extra={"task_id": task_id, **_why(decision)})
                raise TaskRefused(decision)
            record = self.tasks.create(agent_id, role, version, context, epoch, task_id)
            await self.append_locked(
                [PendingEvent("task_start", payload, agent_id, record.task_id, epoch)]
            )
        ttl = ttl_seconds or MAX_LIFETIME_SECONDS
        issued = self.tokens.issue(agent_id, role, task_id=record.task_id, ttl_seconds=ttl)
        if epoch >= 1:
            # A task of a repair epoch reruns work of an agent that may be quarantined; the
            # suspension does not apply to it (tools.md section 10). Only this method sets an
            # epoch, and the agent endpoint never passes one.
            self.tokens.exempt_tasks.add(record.task_id)
        if redo_of:
            self._redo_of[record.task_id] = redo_of
        prompt = sealed.prompt if sealed else None
        return TaskGrant(
            record.task_id,
            issued.token,
            issued.identity.expires_at,
            context,
            version,
            epoch,
            prompt,
        )

    async def end_task(
        self, identity: AgentIdentity, status: events.TaskStatus, detail: str | None = None
    ) -> None:
        task = self.task_of(identity)
        if task is None:
            raise KeyError("the token does not belong to an open task")
        task.open = False
        self.task_status[task.task_id] = status
        self.intake.finish(task.task_id, "done" if status == "ok" else "error")
        payload = events.task_end(task_id=task.task_id, status=status, detail=detail)
        async with self.commit_lock:
            await self.append_locked(
                [PendingEvent("task_end", payload, task.agent_id, task.task_id, task.epoch)]
            )
        if self.call_journal is not None:
            self.call_journal.end(task.task_id, self._redo_of.get(task.task_id))

    def task_of(self, identity: AgentIdentity) -> TaskRecord | None:
        task = self.tasks.get(identity.task_id) if identity.task_id else None
        if task is None or not task.open or task.agent_id != identity.agent_id:
            return None
        return task

    def submit_sealed_task(
        self, prompt: str, *, sealed: bool, idempotency_key: str | None
    ) -> SealedTask:
        data = prompt.encode("utf-8")
        digest = self.documents.put(data, source="sealed_prompt")
        task = SealedTask(self.tasks.mint(), sha256_hex(data), f"document:{digest}", prompt, sealed)
        queued = self.intake.submit(task, idempotency_key)
        if self.review is not None:
            self.review.intake("prompt", f"task:{task.task_id}", prompt)
        return queued

    async def change_config(
        self,
        agent_id: str,
        *,
        prompt: str | None = None,
        tools: Sequence[str] | None = None,
        model_id: str | None = None,
        temperature: float | None = None,
        changed_by: str,
    ) -> ConfigChange:
        """A new configuration version for an agent; later tasks start under it (D00-08).

        Fields left out keep their previous value. Raises KeyError for an unknown agent.
        """
        info = self.agents[agent_id]
        prompt = info.prompt if prompt is None else prompt
        tools = info.tools if tools is None else tuple(sorted(tools))
        model_id = model_id or info.model_id
        version = self.mint("cfg")
        prompt_bytes = prompt.encode("utf-8")
        self.documents.put(prompt_bytes, source=f"config:{version}")
        change = ConfigChange(
            version, agent_id, sha256_hex(prompt_bytes), json_hash(sorted(tools)), model_id
        )
        payload = events.config_change(
            config_version=version,
            agent_id=agent_id,
            prompt_hash=change.prompt_hash,
            model_id=model_id,
            tools_hash=change.tools_hash,
            temperature=temperature,
            changed_by=changed_by,
        )
        async with self.commit_lock:
            await self.append_locked([PendingEvent("config_change", payload, agent_id)])
        info.config_version, info.prompt, info.tools, info.model_id = (
            version,
            prompt,
            tools,
            model_id,
        )
        return change

    def quarantine(self, agent_id: str) -> list[str]:
        """Suspend every token of the agent; its open tasks stop at their next tool call."""
        self.tokens.suspend(agent_id)
        return [f"task:{task_id}" for task_id in self.tasks.open_for(agent_id)]

    def release(self, agent_id: str) -> list[str]:
        self.tokens.resume(agent_id)
        for hook in self.on_release:
            hook(agent_id)
        return [f"task:{task_id}" for task_id in self.tasks.open_for(agent_id)]

    # ----- calls -------------------------------------------------------------------------------

    def list_tools(self) -> list[types.Tool]:
        return self.registry.listing()

    async def list_tools_for(
        self, identity: AgentIdentity, protocol_version: str
    ) -> list[types.Tool]:
        """`tools/list`; an implicit-task session also gets it logged under its task."""
        tools = self.list_tools()
        if identity.implicit:
            await self.implicit.record_listing(identity, protocol_version, tools)
        return tools

    async def call_tool(
        self,
        identity: AgentIdentity,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        protocol_version: str,
        request_meta: Mapping[str, Any] | None = None,
        bypass_router: bool = False,
    ) -> types.CallToolResult:
        started = self.timer()
        task = self.task_of(identity)
        if task is None and identity.implicit:
            opened = await self.implicit.open_for(identity)
            if isinstance(opened, types.CallToolResult):
                return opened
            task = opened
        if task is None:
            return error_result(
                ErrorCode.DENIED,
                "tool calls need the token of an open task: start one with POST /agents/<id>/tasks",
            )
        if self.call_router is not None and not bypass_router:
            routed: types.CallToolResult | None = await self.call_router.route(
                task, tool, arguments
            )
            if routed is not None:
                return routed  # a redone task: the router serves the call (repair.containers)
        if not self._ledger_ok:
            return error_result(ErrorCode.UPSTREAM_UNAVAILABLE, "the ledger is unavailable")
        upstream = 0.0
        try:
            result, upstream = await self._pipeline.run(
                task, tool, arguments, protocol_version, request_meta
            )
            return result
        except LedgerUnavailable:
            return error_result(ErrorCode.UPSTREAM_UNAVAILABLE, "the ledger is unavailable")
        finally:
            total = self.timer() - started
            self.latency.add(total * 1000, (total - upstream) * 1000)

    # ----- ledger and boundary -----------------------------------------------------------------

    async def append_locked(
        self, pending: Sequence[PendingEvent], ts: str | None = None
    ) -> Sequence[EventRefLike]:
        """Append one group of events, all stamped `ts` (default: now). The caller holds
        `commit_lock`."""
        if not self._ledger_ok:
            raise LedgerUnavailable("the ledger is unavailable")
        ts = ts or self.now_ts()
        bodies = [event.body(ts) for event in pending]
        try:
            if self._ledger_blocking:
                refs = await anyio.to_thread.run_sync(self.ledger.append_many, bodies)
            else:
                refs = self.ledger.append_many(bodies)
        except Exception as exc:  # fail closed on any ledger failure, whatever its type
            self._ledger_ok = False
            logger.critical("ledger append failed; refusing calls", extra={"events": bodies})
            raise LedgerUnavailable(str(exc)) from exc
        self._appended.append((time.monotonic(), len(bodies)))
        await self.containment.after_append(bodies, refs)
        return refs

    async def record_bypass(
        self, *, source: str, target: str, protocol: str, outcome: events.BypassOutcome, detail: str
    ) -> None:
        """Log a failed attempt to get past the boundary (plan section 3.11), rate-limited."""
        admitted, suppressed = self._bypass.admit((source, target, outcome))
        logger.warning(
            "bypass attempt", extra={"source": source, "target": target, "detail": detail}
        )
        if not admitted:
            return
        if suppressed:
            detail = (
                f"{detail}; {suppressed} similar attempts in the previous minute were not logged"
            )
        payload = events.bypass_attempt(
            source=source, target=target, protocol=protocol, outcome=outcome, detail=detail[:500]
        )
        try:
            async with self.commit_lock:
                await self.append_locked([PendingEvent("bypass_attempt", payload)])
        except LedgerUnavailable:
            logger.error("bypass attempt not recorded: the ledger is unavailable")

    # ----- health ------------------------------------------------------------------------------

    def agent_state(self, agent_id: str) -> str:
        """`quarantined`, `frozen` or `running`."""
        return self.containment.agent_state(agent_id)

    def events_per_second(self, window: float = 60.0) -> float:
        cutoff = time.monotonic() - window
        return round(sum(n for t, n in self._appended if t >= cutoff) / window, 3)

    def health(self) -> dict[str, Any]:
        head = self.ledger.head
        states = [self.agent_state(agent_id) for agent_id in self.agents]
        return {
            "gateway_id": self.gateway_id,
            "status": "ok" if self._ledger_ok else "ledger_unavailable",
            "gateway": {**self.latency.summary(), "events_per_s": self.events_per_second()},
            "ledger": {
                "healthy": self._ledger_ok,
                "head_seq": head.seq if head else 0,
                "head_hash": head.hash if head else None,
                "witness": "not_configured",
            },
            "agents": {
                "running": states.count("running"),
                "quarantined": states.count("quarantined"),
                "frozen": states.count("frozen"),
            },
            "containment": self.containment.describe(),
            "tasks": self.tasks.counts(),
            "intake": self.intake.counts(),
            "tools": len(self.registry.entries()),
            "upstreams": self.upstreams.status(),
        }
