"""The containment ladder below the fence (plan section 3.6): hold, freeze and halt.

Quarantine, the second rung, lives in the gateway's token service (a quarantined agent's tokens are
suspended), so this module keeps only the state the token service does not:

- a **hold** on one action: calls of one task, optionally to one tool, wait with RB_HELD;
- a **freeze** on one capability: a tool or an effect class held for everyone, or for one agent
  (`Capability(agent_id=...)` with no tool and no class freezes every state-changing call of that
  agent, which is the per-agent freeze of the control API);
- a **safe-point halt**: no new tasks, every running task stops at its next tool call, every effect
  is held. Writes are per-call transactions, so nothing is half-committed.

Every operation is idempotent and returns whether it changed anything.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Capability:
    """What a freeze covers. A field left as None matches anything."""

    tool: str | None = None
    effect_class: str | None = None
    agent_id: str | None = None

    def covers(self, *, tool: str, effect_class: str, agent_id: str, read_only: bool) -> bool:
        if self.agent_id is not None and self.agent_id != agent_id:
            return False
        if self.tool is not None:
            return self.tool == tool
        if read_only:
            return False  # a class or agent freeze holds state changes, not reads
        return self.effect_class is None or self.effect_class == effect_class

    def describe(self) -> dict[str, Any]:
        return {"tool": self.tool, "effect_class": self.effect_class, "agent_id": self.agent_id}


@dataclass(frozen=True, slots=True)
class Hold:
    """One held action: the calls of one task, or of one task to one tool."""

    task_id: str
    tool: str | None = None

    def covers(self, *, task_id: str, tool: str) -> bool:
        return self.task_id == task_id and (self.tool is None or self.tool == tool)

    def describe(self) -> dict[str, Any]:
        return {"task": f"task:{self.task_id}", "tool": self.tool}


class Ladder:
    def __init__(self) -> None:
        self.holds: set[Hold] = set()
        self.frozen: set[Capability] = set()
        self.halted = False
        self.on_change: Callable[[], None] | None = None
        """Called after a rung changes, so a gateway that keeps state can write it down."""

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    @property
    def idle(self) -> bool:
        """True when no rung is engaged, so a call needs no ladder check."""
        return not (self.holds or self.frozen or self.halted)

    def hold(self, hold: Hold) -> bool:
        if hold in self.holds:
            return False
        self.holds.add(hold)
        self._changed()
        return True

    def unhold(self, hold: Hold) -> bool:
        if hold not in self.holds:
            return False
        self.holds.discard(hold)
        self._changed()
        return True

    def freeze(self, capability: Capability) -> bool:
        if capability in self.frozen:
            return False
        self.frozen.add(capability)
        self._changed()
        return True

    def unfreeze(self, capability: Capability) -> bool:
        if capability not in self.frozen:
            return False
        self.frozen.discard(capability)
        self._changed()
        return True

    def agent_frozen(self, agent_id: str) -> bool:
        return Capability(agent_id=agent_id) in self.frozen

    def halt(self) -> bool:
        changed, self.halted = not self.halted, True
        self._changed()
        return changed

    def resume(self) -> bool:
        changed, self.halted = self.halted, False
        self._changed()
        return changed

    def held_reason(
        self, *, task_id: str, agent_id: str, tool: str, effect_class: str, read_only: bool
    ) -> str | None:
        """Why the ladder holds this call, or None when it may run."""
        if self.halted:
            return "the system is halted at a safe point; an operator must resume it"
        for hold in self.holds:
            if hold.covers(task_id=task_id, tool=tool):
                return f"this action of task:{task_id} is held by an operator"
        for cap in self.frozen:
            if cap.covers(
                tool=tool, effect_class=effect_class, agent_id=agent_id, read_only=read_only
            ):
                return f"the capability {_name(cap)} is frozen"
        return None

    def effect_held(self, *, kind: str, effect_class: str, agent_id: str | None) -> bool:
        """Whether the outbox must keep a due effect (halt, or a frozen capability covering it)."""
        if self.halted:
            return True
        return any(
            cap.covers(
                tool=kind, effect_class=effect_class, agent_id=agent_id or "", read_only=False
            )
            for cap in self.frozen
        )

    def describe(self) -> dict[str, Any]:
        return {
            "halted": self.halted,
            "holds": sorted((h.describe() for h in self.holds), key=_sort_key),
            "frozen_capabilities": sorted((c.describe() for c in self.frozen), key=_sort_key),
        }


def _name(cap: Capability) -> str:
    parts = [
        f"{label} {value}"
        for label, value in (
            ("tool", cap.tool),
            ("class", cap.effect_class),
            ("agent", cap.agent_id),
        )
        if value is not None
    ]
    return ", ".join(parts) or "everything"


def _sort_key(item: dict[str, Any]) -> str:
    return repr(sorted(item.items(), key=lambda kv: kv[0]))
