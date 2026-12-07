"""Judge sessions on the public endpoint: ownership, abuse limits and a guarded reset (R9, D00-70).
Several judges may use the endpoint at once, on one shared world. The design (contracts/ops_mcp.md
OPS-22, changed by R15):
- a session is named by `Mcp-Session-Id` (legacy protocol), else by the `X-Rippleback-Session`
  header, else by a hash of the caller's address and user agent;
- everything a session starts is owned by it: tasks, jobs, faults it injected, incidents opened
  on them. Reads of tasks and jobs are scoped to the owner; an id another session owns answers
  "not found" as an unknown id would. Incidents are different: every session may read every
  incident (one a monitor alert opened is nobody's), and only the session that injected the fault
  may approve or execute its repair while that session is live;
- a session is live for `IDLE_EXPIRY_S` after its last call. An id owned by an expired session, or
  by none, can be worked on by any session, and never blocks a reset. A reset closes such an
  incident with a ledger note ("abandoned by session ...");
- a reset wipes the shared world, so it is refused while a live other session has an open incident
  or a task in flight, with a message that names what blocks it and says when that session expires.
  A session's own open work never blocks its own reset;
- each session has a request rate, a task count and a count of model-driven actions. The count is
  the session's model budget: a task or repair run that calls the model is one action, and the
  proxy's per-task cap bounds what one action can spend, while its global cap bounds them all. A
  limit answers a plain sentence, never an error trace.
The module holds state in memory and takes the clock from its caller, so tests need no sleeping.
Idle sessions with no open work are forgotten after an hour, so the registry does not grow with the
number of visitors.
"""

from __future__ import annotations

import hashlib
import math
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

WINDOW_S: Final = 60.0
KINDS: Final = ("task", "incident", "job")
IDLE_EXPIRY_S: Final = 600.0
"""A session owns what it started until this long after its last call (10 minutes)."""
FORGET_AFTER_S: Final = 3600.0
PRUNE_EVERY: Final = 256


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
    last_seen: float = 0.0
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


def session_label(session_id: str) -> str:
    """A short name for a session that is safe to show to another one."""
    return hashlib.sha256(session_id.encode()).hexdigest()[:8]


def bare(identifier: str) -> str:
    """An id without its `task:`, `incident:` or `job:` prefix."""
    head, sep, tail = identifier.partition(":")
    return tail if sep and head in KINDS else identifier


def in_words(seconds: float) -> str:
    """How long until something happens, for a sentence a judge reads."""
    if seconds < 60:
        return "less than a minute"
    minutes = math.ceil(seconds / 60)
    return "about 1 minute" if minutes == 1 else f"about {minutes} minutes"


class SessionRegistry:
    def __init__(self, limits: Limits | None = None, expiry_s: float = IDLE_EXPIRY_S) -> None:
        self.limits = limits or Limits()
        self.expiry_s = expiry_s
        self._sessions: dict[str, Session] = {}
        self._owner: dict[tuple[str, str], str] = {}
        self._co: dict[tuple[str, str], set[str]] = {}
        self._admits = 0

    def session(self, session_id: str, now: float) -> Session:
        found = self._sessions.get(session_id)
        if found is None:
            found = self._sessions[session_id] = Session(session_id, now, last_seen=now)
        return found

    # ----- liveness ---------------------------------------------------------------------------
    def expires_in(self, session_id: str, now: float) -> float | None:
        """Seconds until the session expires; None when it is unknown (nothing it owned is held)."""
        found = self._sessions.get(session_id)
        return None if found is None else max(0.0, self.expiry_s - (now - found.last_seen))

    def expired(self, session_id: str, now: float) -> bool:
        found = self._sessions.get(session_id)
        return found is None or now - found.last_seen >= self.expiry_s

    def prune(self, now: float) -> int:
        """Forget sessions idle for an hour that hold no open work; returns how many."""
        gone = [
            sid
            for sid, s in self._sessions.items()
            if now - s.last_seen > FORGET_AFTER_S and not any(s.owned.values())
        ]
        for sid in gone:
            for key in self._sessions.pop(sid).owned:
                if self._owner.get(key) == sid:
                    del self._owner[key]
                self._co.pop(key, None)
        return len(gone)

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
        s.last_seen = now
        self._admits += 1
        if self._admits % PRUNE_EVERY == 0:
            self.prune(now)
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

    # ----- ownership --------------------------------------------------------------------------
    def claim(self, session_id: str, kind: str, identifier: str, now: float) -> bool:
        """Own an id. False when another live session already owns it; an id whose owner has
        expired passes to the caller."""
        key = (kind, bare(identifier))
        owner = self._owner.get(key)
        if owner is not None and owner != session_id and self.expired(owner, now):
            self.release(kind, identifier)
            owner = None
        if owner is None:
            owner = self._owner[key] = session_id
        if owner == session_id:
            self.session(session_id, now).owned.setdefault(key, True)
        return owner == session_id

    def share(self, session_id: str, kind: str, identifier: str) -> None:
        """Let a second session act on an id as well: every session whose own fault produced it."""
        self._co.setdefault((kind, bare(identifier)), set()).add(session_id)

    def visible(self, session_id: str, kind: str, identifier: str) -> bool:
        """Whether the session may see an id. Every incident is readable by every session; a task
        or job is its owner's, or nobody's."""
        if kind == "incident":
            return True
        owner = self._owner.get((kind, bare(identifier)))
        return owner is None or owner == session_id

    def owner(self, kind: str, identifier: str) -> str | None:
        return self._owner.get((kind, bare(identifier)))

    def may_change(self, session_id: str, kind: str, identifier: str, now: float) -> bool:
        """Whether the session may act on (approve, execute, release) what the id names: it owns
        it or produced it, or nobody live does."""
        key = (kind, bare(identifier))
        owner = self._owner.get(key)
        return (
            owner is None
            or owner == session_id
            or session_id in self._co.get(key, ())
            or self.expired(owner, now)
        )

    def clear_work(self) -> None:
        """A reset wipes the world, so no id from before it means anything."""
        self._owner.clear()
        self._co.clear()
        for s in self._sessions.values():
            s.owned.clear()

    def release(self, kind: str, identifier: str) -> None:
        """Forget who owned an id, so the next session that works on it owns it."""
        key = (kind, bare(identifier))
        self._co.pop(key, None)
        owner = self._owner.pop(key, None)
        held = self._sessions.get(owner) if owner is not None else None
        if held is not None:
            held.owned.pop(key, None)

    def close(self, kind: str, identifier: str) -> None:
        key = (kind, bare(identifier))
        owner = self._owner.get(key)
        held = self._sessions.get(owner) if owner is not None else None
        if held is not None and key in held.owned:
            held.owned[key] = False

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

    def foreign_open(self, session_id: str, now: float | None = None) -> list[tuple[str, str]]:
        """Open tasks and incidents that other sessions own. With `now`, only those whose owner
        has not expired."""
        return [(kind, ident) for kind, ident, _ in self.foreign_work(session_id, now)]

    def foreign_work(
        self, session_id: str, now: float | None = None, *, expired: bool = False
    ) -> list[tuple[str, str, str]]:
        """(kind, id, owner) of open tasks and incidents other sessions own: the live owners', or
        with `expired` the expired owners' (with no `now`, every owner is live)."""
        return [
            (key[0], key[1], other.session_id)
            for other in self._sessions.values()
            if other.session_id != session_id
            and (now is not None and self.expired(other.session_id, now)) is expired
            for key, is_open in other.owned.items()
            if is_open and key[0] in ("task", "incident")
        ]

    def reset_refusal(
        self, kind: str, identifier: str, owner: str | None = None, now: float | None = None
    ) -> Refusal:
        what = (
            f"an open incident ({identifier})"
            if kind == "incident"
            else f"a task in flight ({identifier})"
        )
        when = ""
        left = None if owner is None or now is None else self.expires_in(owner, now)
        if owner is not None and left is not None:
            when = (
                f" It belongs to session {session_label(owner)}, which expires in "
                f"{in_words(left)} unless it makes another call (a session expires after "
                f"{in_words(self.expiry_s)} without one); after that a reset closes it."
            )
        return Refusal(
            "reset_refused",
            f"Reset refused: another session has {what}, and a reset would wipe it.{when} "
            "Nothing was changed. Try again after that session finishes its repair, "
            "or do not reset: your own tasks and faults are already separate from theirs.",
        )

    def guard_reset(self, session_id: str, now: float | None = None) -> Refusal | None:
        """Refuse a reset while a live other session has open work the reset would wipe."""
        foreign = sorted(
            self.foreign_work(session_id, now), key=lambda k: (k[0] != "incident", k[1])
        )
        return self.reset_refusal(*foreign[0], now) if foreign else None
