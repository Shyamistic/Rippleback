"""`Containment`: the ladder, the fences and the gateway hooks in one object (plan section 3.6).

The gateway core owns one `Containment`. Every operation takes the commit lock, so it is ordered
with commits: once `quarantine` returns, no later call of that agent commits anything but its own
refusal, and once `install_fence` returns, every commit has been judged against the fence.
Operations are idempotent: repeating one returns the current state and changes nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rippleback.closure import ObjRef
from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.events import EventRefLike
from rippleback.gateway.policy import Decision

from .fence import Fence, FenceManager, VersionTable
from .ladder import Capability, Hold, Ladder
from .policy import ContainmentPolicy
from .rooted import agent_roots

if TYPE_CHECKING:
    from rippleback.gateway.core import GatewayCore

logger = logging.getLogger(__name__)


def default_inbox(agent_id: str) -> str:
    """The queue `msg.send(to=agent_id)` fills (the W03 fake store's naming)."""
    return f"inbox.{agent_id}"


class ReleaseRefused(Exception):
    """An open fence still covers the agent's work; repair those incidents first."""

    def __init__(self, agent_id: str, incident_ids: list[str]) -> None:
        self.agent_id = agent_id
        self.incident_ids = incident_ids
        names = " and ".join(incident_ids)
        super().__init__(
            f"This agent still has tainted work under an open fence; repair incident {names} first."
        )


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    """A per-agent operation's result: the agent's state now and whether the call changed it."""

    agent_id: str
    state: str
    changed: bool
    tasks: list[str]
    incident_ids: list[str]


class Containment:
    def __init__(
        self,
        core: GatewayCore,
        *,
        inbox_queue: Callable[[str], str] = default_inbox,
        versions: VersionTable | None = None,
    ) -> None:
        self.core = core
        self.ladder = Ladder()
        self.fences = FenceManager(core, versions)
        self.policy = ContainmentPolicy(self, inbox_queue)

    # ----- state -------------------------------------------------------------------------------

    def quarantined_agents(self) -> list[str]:
        return [a for a in self.core.agents if self.core.tokens.is_suspended(a)]

    def any_quarantined(self) -> bool:
        return any(self.core.tokens.is_suspended(a) for a in self.core.agents)

    def agent_state(self, agent_id: str) -> str:
        """`quarantined`, `frozen` or `running`, the states `list_agents` reports."""
        if self.core.tokens.is_suspended(agent_id):
            return "quarantined"
        if self.ladder.agent_frozen(agent_id):
            return "frozen"
        return "running"

    def covering(self, agent_id: str) -> list[str]:
        """Incidents whose open fence holds tainted work of this agent."""
        return sorted(f.incident_id for f in self.fences.open_fences() if f.covers_agent(agent_id))

    def effect_releasable(
        self, effect: ObjRef, *, kind: str, effect_class: str, agent_id: str | None
    ) -> bool:
        """Rule 3 and the ladder for the outbox: may this due effect be released now?"""
        if any(effect in fence.index.members for fence in self.fences.open_fences()):
            return False
        return not self.ladder.effect_held(kind=kind, effect_class=effect_class, agent_id=agent_id)

    def describe(self) -> dict[str, Any]:
        """The containment state for the control API and `get_system_health`."""
        fences = [fence.describe() for fence in self.fences.fences.values()]
        return {
            **self.ladder.describe(),
            "quarantined_agents": sorted(self.quarantined_agents()),
            "frozen_agents": sorted(a for a in self.core.agents if self.ladder.agent_frozen(a)),
            "incidents_open": sum(1 for fence in fences if fence["status"] == "open"),
            "fences": fences,
        }

    def claim_exclusions(self, epoch: int) -> list[ObjRef]:
        """The queue items and messages a `queue.claim` of a task of `epoch` must not be handed
        while a fence stands (D00-60). The gateway forwards them to the store with the claim, which
        refuses the claim when the queue head is one of them, so the item stays queued."""
        held = {
            ref
            for fence in self.fences.open_fences()
            if fence.applies_to(epoch)
            for ref in fence.index.claimables
        }
        return sorted(held)

    # ----- gateway hooks -----------------------------------------------------------------------

    def check_start(self, agent_id: str, config_version: str, epoch: int) -> Decision:
        """Whether a task may start; the caller holds the commit lock (tools.md section 10)."""
        if self.core.tokens.is_suspended(agent_id) and epoch == 0:
            return Decision.quarantine(f"agent {agent_id} is quarantined")
        if self.ladder.halted and epoch == 0:
            return Decision.hold("the system is halted at a safe point; no new tasks start")
        config = f"config:{config_version}"
        for fence in self.fences.open_fences():
            if fence.applies_to(epoch) and config in fence.index.members:
                return Decision.deny(
                    f"the configuration {config} is part of open incident {fence.incident_id}; "
                    "tasks under it wait for the repair",
                    code=ErrorCode.FENCED,
                    derived_from=(config,),
                )
        return Decision()

    async def after_append(
        self, bodies: Sequence[Mapping[str, object]], refs: Sequence[EventRefLike]
    ) -> None:
        """Called by the gateway after every append, under the commit lock."""
        self.fences.record(bodies, refs)
        await self.fences.after_append()

    # ----- the ladder --------------------------------------------------------------------------

    async def hold(self, task_id: str, tool: str | None = None) -> bool:
        async with self.core.commit_lock:
            changed = self.ladder.hold(Hold(task_id, tool))
        logger.warning("hold", extra={"task_id": task_id, "tool": tool, "changed": changed})
        return changed

    async def unhold(self, task_id: str, tool: str | None = None) -> bool:
        async with self.core.commit_lock:
            return self.ladder.unhold(Hold(task_id, tool))

    async def freeze(self, capability: Capability) -> bool:
        async with self.core.commit_lock:
            changed = self.ladder.freeze(capability)
        logger.warning("freeze", extra={**capability.describe(), "changed": changed})
        return changed

    async def unfreeze(self, capability: Capability) -> bool:
        async with self.core.commit_lock:
            return self.ladder.unfreeze(capability)

    async def halt(self) -> bool:
        async with self.core.commit_lock:
            changed = self.ladder.halt()
        logger.warning("safe-point halt", extra={"changed": changed})
        return changed

    async def resume(self) -> bool:
        async with self.core.commit_lock:
            return self.ladder.resume()

    async def quarantine(self, agent_id: str, reason: str | None = None) -> AgentOutcome:
        """Suspend the agent's tokens and hold its inbox; other agents keep working."""
        async with self.core.commit_lock:
            changed = not self.core.tokens.is_suspended(agent_id)
            paused = self.core.quarantine(agent_id)
        logger.warning("agent quarantined", extra={"agent_id": agent_id, "reason": reason})
        return AgentOutcome(agent_id, "quarantined", changed, paused, self.covering(agent_id))

    async def freeze_agent(self, agent_id: str, reason: str | None = None) -> AgentOutcome:
        """Hold every state-changing call of one agent; its reads continue."""
        async with self.core.commit_lock:
            changed = self.ladder.freeze(Capability(agent_id=agent_id))
            tasks = [f"task:{t}" for t in self.core.tasks.open_for(agent_id)]
        logger.warning("agent frozen", extra={"agent_id": agent_id, "reason": reason})
        state = self.agent_state(agent_id)
        return AgentOutcome(agent_id, state, changed, tasks, self.covering(agent_id))

    async def release_agent(self, agent_id: str) -> AgentOutcome:
        """Lift the agent's quarantine and freeze. Raises `ReleaseRefused` while an open fence
        covers its work."""
        async with self.core.commit_lock:
            covering = self.covering(agent_id)
            if covering:
                raise ReleaseRefused(agent_id, covering)
            changed = self.core.tokens.is_suspended(agent_id)
            changed = self.ladder.unfreeze(Capability(agent_id=agent_id)) or changed
            resumed = self.core.release(agent_id)
        logger.warning("agent released", extra={"agent_id": agent_id, "changed": changed})
        return AgentOutcome(agent_id, "running", changed, resumed, [])

    # ----- the fence ---------------------------------------------------------------------------

    async def install_fence(self, incident_id: str, roots: Iterable[ObjRef]) -> Fence:
        """Install the incident's fence, or extend it when the roots grew."""
        return await self.fences.install(incident_id, roots)

    async def fence_agent(
        self, incident_id: str, agent_id: str, *, since_seq: int | None = None
    ) -> Fence:
        """Fence the damage set rooted at an agent's tasks (what `rollback_agent` contains)."""
        return await self.fences.install(
            incident_id, pick=lambda view: agent_roots(view, agent_id, since_seq=since_seq)
        )

    async def release_fence(self, incident_id: str) -> tuple[Fence, bool]:
        return await self.fences.release(incident_id)
