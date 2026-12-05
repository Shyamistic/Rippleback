"""Judge sessions on the public endpoint: ownership, abuse limits and a guarded reset (R9, D00-70).
Several judges may use the endpoint at once, on one shared world. The design (contracts/ops_mcp.md
OPS-22):
- a session is named by `Mcp-Session-Id` (legacy protocol), else by the `X-Rippleback-Session`
  header, else by a hash of the caller's address and user agent;
- everything a session starts is owned by it: tasks, faults it injected, incidents opened on them.
  Reads of incidents and results are scoped to the owner; an id from another session answers
  "not found" as an unknown id would;
- a reset wipes the shared world, so it is refused while another session has an open incident or
  a task in flight, with a message naming what blocks it. A session's own open work never blocks
  its own reset;
- each session has a request rate, a task count and a model-spend budget. A limit answers a plain
  sentence, never an error trace. The proxy's global cap is a separate, outer limit.
The module holds state in memory and takes the clock from its caller, so tests need no sleeping.
"""

from __future__ import annotations

import hashlib
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from .llmproxy.config import NANO_PER_MINOR

WINDOW_S: Final = 60.0


@dataclass(frozen=True, slots=True)
class Limits:
    requests_per_minute: int = 60
    tasks: int = 40
    model_spend_minor: int = 60
    """Cents of model spend one session may cause; the proxy's global cap bounds all sessions."""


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
    tasks: dict[str, bool] = field(default_factory=dict)
    """Task id -> still in flight."""
    incidents: dict[str, bool] = field(default_factory=dict)
    """Incident id -> still open."""
    spend_nano: int = 0


def session_key(headers: Mapping[str, str], peer: str = "", agent: str = "") -> str:
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in ("mcp-session-id", "x-rippleback-session"):
        value = lowered.get(name, "").strip()
        if value:
            return value[:80]
    digest = hashlib.sha256(f"{peer}|{agent or lowered.get('user-agent', '')}".encode())
    return f"anon-{digest.hexdigest()[:12]}"


class SessionRegistry:
    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        self._sessions: dict[str, Session] = {}

    def session(self, session_id: str, now: float) -> Session:
        found = self._sessions.get(session_id)
        if found is None:
            found = self._sessions[session_id] = Session(session_id, now)
        return found

    def admit(self, session_id: str, now: float, *, starts_task: bool = False) -> Refusal | None:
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
        if starts_task and len(s.tasks) >= limit.tasks:
            return Refusal(
                "task_limit",
                f"This session has already started {limit.tasks} tasks, which is the limit "
                "for one session. Nothing was started.",
            )
        if s.spend_nano >= limit.model_spend_minor * NANO_PER_MINOR:
            return Refusal(
                "spend_limit",
                f"This session has used its model budget of {limit.model_spend_minor} cents. "
                "Calls that need the model are refused; reads and repairs still work.",
            )
        s.stamps.append(now)
        return None

    def own_task(self, session_id: str, task_id: str, now: float) -> None:
        self.session(session_id, now).tasks[task_id] = True

    def end_task(self, task_id: str) -> None:
        for s in self._sessions.values():
            if task_id in s.tasks:
                s.tasks[task_id] = False

    def own_incident(self, session_id: str, incident_id: str, now: float) -> None:
        self.session(session_id, now).incidents[incident_id] = True

    def close_incident(self, incident_id: str) -> None:
        for s in self._sessions.values():
            if incident_id in s.incidents:
                s.incidents[incident_id] = False

    def add_spend(self, session_id: str, nano: int, now: float) -> None:
        self.session(session_id, now).spend_nano += max(0, nano)

    def owns(self, session_id: str, kind: str, identifier: str) -> bool:
        s = self._sessions.get(session_id)
        if s is None:
            return False
        return identifier in (s.tasks if kind == "task" else s.incidents)

    def guard_reset(self, session_id: str) -> Refusal | None:
        """Refuse a reset while another session has open work the reset would wipe."""
        for other in self._sessions.values():
            if other.session_id == session_id:
                continue
            open_incidents = [i for i, is_open in other.incidents.items() if is_open]
            running = [t for t, is_running in other.tasks.items() if is_running]
            if open_incidents or running:
                what = (
                    f"an open incident ({open_incidents[0]})"
                    if open_incidents
                    else f"a task in flight ({running[0]})"
                )
                return Refusal(
                    "reset_refused",
                    f"Reset refused: another session has {what}, and a reset would wipe it. "
                    "Nothing was changed. Try again after that session finishes its repair, "
                    "or do not reset: your own tasks and faults are already separate from "
                    "theirs.",
                )
        return None
