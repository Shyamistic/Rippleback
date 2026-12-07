"""Judge sessions on the public endpoint: ownership, abuse limits and a guarded reset (R9, D00-70).
Several judges may use the endpoint at once, on one shared world. The design (contracts/ops_mcp.md
OPS-22):
- a session is named by `Mcp-Session-Id` (legacy protocol), else by the `X-Rippleback-Session`
  header, else by a hash of the caller's address and user agent;
- everything a session starts is owned by it: tasks, jobs, faults it injected, incidents opened
  on them. Reads of incidents, tasks and jobs are scoped to the owner; an id another session owns
  answers "not found" as an unknown id would. An id nobody owns (the seeded scenario, an incident a
  monitor alert opened) belongs to the first session that works on it;
- a reset wipes the shared world, so it is refused while another session has an open incident or
  a task in flight, with a message naming what blocks it. A session's own open work never blocks
  its own reset;
- each session has a request rate, a task count and a count of model-driven actions. The count is
  the session's model budget: a task or repair run that calls the model is one action, and the
  proxy's per-task cap bounds what one action can spend, while its global cap bounds them all. A
  limit answers a plain sentence, never an error trace.
The module holds state in memory and takes the clock from its caller, so tests need no sleeping.
"""

from __future__ import annotations

import hashlib
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

WINDOW_S: Final = 60.0
KINDS: Final = ("task", "incident", "job")


@dataclass(frozen=True, slots=True)
class Limits:
    requests_per_minute: int = 120
    tasks: int = 40
    model_actions: int = 300
    """Model-driven actions (a task, a repair run, a fault that runs a task) per session."""


@dataclass(frozen=True, slots=True)
class Refusal:
    """A plain answer for a refused call: what was refused, why, and what to do."""

    reason: str
    message: str


@dataclass(slots=True)
class Session:
    session_id: str
    opened: float
    stamps: deque[float] = field(default_factory=deque)
    owned: dict[tuple[str, str], bool] = field(default_factory=dict)
    """(kind, id) -> still open: a task in flight, an incident not yet repaired, a running job."""
    model_actions: int = 0


def session_key(headers: Mapping[str, str], peer: str = "", agent: str = "") -> str:
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in ("mcp-session-id", "x-rippleback-session"):
        value = lowered.get(name, "").strip()
        if value:
            return value[:80]
    digest = hashlib.sha256(f"{peer}|{agent or lowered.get('user-agent', '')}".encode())
    return f"anon-{digest.hexdigest()[:12]}"


def bare(identifier: str) -> str:
    """An id without its `task:`, `incident:` or `job:` prefix."""
    head, sep, tail = identifier.partition(":")
    return tail if sep and head in KINDS else identifier


class SessionRegistry:
    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        self._sessions: dict[str, Session] = {}
        self._owner: dict[tuple[str, str], str] = {}

    def session(self, session_id: str, now: float) -> Session:
        found = self._sessions.get(session_id)
        if found is None:
            found = self._sessions[session_id] = Session(session_id, now)
        return found

    def admit(
        self,
        session_id: str,
        now: float,
        *,
        starts_task: bool = False,
        model_action: bool = False,
    ) -> Refusal | None:
        """Count one request; refuse it when the session is over a limit."""
        s = self.session(session_id, now)
        while s.stamps and now - s.stamps[0] > WINDOW_S:
            s.stamps.popleft()
        limit = self.limits
        if len(s.stamps) >= limit.requests_per_minute:
            return Refusal(
                "rate_limit",
                f"This session has made {limit.requests_per_minute} requests in the last "
                "minute, which is the limit. Wait a minute and try again.",
            )
        if starts_task and sum(1 for k in s.owned if k[0] == "task") >= limit.tasks:
            return Refusal(
                "task_limit",
                f"This session has already started {limit.tasks} tasks, which is the limit "
                "for one session. Nothing was started. To continue, start a new session (send a "
                "different X-Rippleback-Session header, or connect with a new client).",
            )
        if model_action and s.model_actions >= limit.model_actions:
            return Refusal(
                "spend_limit",
                f"This session has used its model budget of {limit.model_actions} AI-driven "
                "actions. Anything that needs the model is refused now; reads, receipts and "
                "repairs of work already done still work. To continue, start a new session "
                "(send a different X-Rippleback-Session header, or connect with a new client "
                "and address); this count does not clear with time.",
            )
        s.stamps.append(now)
        if model_action:
            s.model_actions += 1
        return None

    def claim(self, session_id: str, kind: str, identifier: str, now: float) -> bool:
        """Own an id. False when another session already owns it."""
        key = (kind, bare(identifier))
        owner = self._owner.setdefault(key, session_id)
        if owner == session_id:
            self.session(session_id, now).owned.setdefault(key, True)
        return owner == session_id

    def visible(self, session_id: str, kind: str, identifier: str) -> bool:
        """Whether the session may see an id: its own, or one nobody owns."""
        owner = self._owner.get((kind, bare(identifier)))
        return owner is None or owner == session_id

    def owner(self, kind: str, identifier: str) -> str | None:
        return self._owner.get((kind, bare(identifier)))

    def clear_work(self) -> None:
        """A reset wipes the world, so no id from before it means anything."""
        self._owner.clear()
        for s in self._sessions.values():
            s.owned.clear()

    def release(self, kind: str, identifier: str) -> None:
        """Forget who owned an id, so the next session that works on it owns it."""
        key = (kind, bare(identifier))
        owner = self._owner.pop(key, None)
        if owner is not None:
            self._sessions[owner].owned.pop(key, None)

    def close(self, kind: str, identifier: str) -> None:
        key = (kind, bare(identifier))
        owner = self._owner.get(key)
        if owner is not None and key in self._sessions[owner].owned:
            self._sessions[owner].owned[key] = False

    # Names the first version of this library used.
    def own_task(self, session_id: str, task_id: str, now: float) -> None:
        self.claim(session_id, "task", task_id, now)

    def end_task(self, task_id: str) -> None:
        self.close("task", task_id)

    def own_incident(self, session_id: str, incident_id: str, now: float) -> None:
        self.claim(session_id, "incident", incident_id, now)

    def close_incident(self, incident_id: str) -> None:
        self.close("incident", incident_id)

    def owns(self, session_id: str, kind: str, identifier: str) -> bool:
        return self._owner.get((kind, bare(identifier))) == session_id

    def foreign_open(self, session_id: str) -> list[tuple[str, str]]:
        """Open tasks and incidents that other sessions own."""
        return [
            key
            for other in self._sessions.values()
            if other.session_id != session_id
            for key, is_open in other.owned.items()
            if is_open and key[0] in ("task", "incident")
        ]

    @staticmethod
    def reset_refusal(kind: str, identifier: str) -> Refusal:
        what = (
            f"an open incident ({identifier})"
            if kind == "incident"
            else f"a task in flight ({identifier})"
        )
        return Refusal(
            "reset_refused",
            f"Reset refused: another session has {what}, and a reset would wipe it. "
            "Nothing was changed. Try again after that session finishes its repair, "
            "or do not reset: your own tasks and faults are already separate from theirs.",
        )

    def guard_reset(self, session_id: str) -> Refusal | None:
        """Refuse a reset while another session has open work the reset would wipe."""
        foreign = sorted(self.foreign_open(session_id), key=lambda k: (k[0] != "incident", k[1]))
        return self.reset_refusal(*foreign[0]) if foreign else None
