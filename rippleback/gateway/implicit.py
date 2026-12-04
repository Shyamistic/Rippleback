"""Implicit-task mode: one task per session for a client that never calls the control API.

An external application holds one agent credential, issued by the control plane with
`implicit: true` (a `mode: "implicit"` claim), and sends it as a bearer header on its MCP endpoint
`/agents/<agent_id>/mcp`. It never starts or ends a task. The gateway does both (contracts/tools.md
section 1.1, D00-61):

- A session is one credential: the token's `jti`. The first `tools/list` or `tools/call` with that
  token opens a task through `GatewayCore.start_task`, so the policy chain's `start` hook, the
  fence and quarantine apply as for an explicit task. The task's `task_start` carries
  `mode: "implicit"`. Every later call goes through the same call pipeline, so capture, the policy
  chain and the monitor are the same as for an explicit task.
- The session ends, with a `task_end`, when the token expires, when no request has arrived for
  `idle_seconds`, or at shutdown. A request after an idle end opens a new task.
- `tools/list` is logged as a `tool_call` and `tool_result` pair named `tools/list` (read-only, no
  `derived_from`), so the listing the app saw is in the ledger under its task.

Sessions are kept in memory. After a gateway restart the same token opens a new task.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Final

import anyio
import mcp_types as types

from . import events
from .capture import stable_hash
from .errors import ErrorCode, error_result
from .events import PendingEvent
from .sources import Clock
from .tasks import TaskRecord
from .tokens import AgentIdentity

if TYPE_CHECKING:
    from .core import GatewayCore

logger = logging.getLogger(__name__)

IDLE_SECONDS: Final = 120.0
LIST_TOOL: Final = "tools/list"


@dataclass(slots=True)
class _Session:
    task_id: str
    identity: AgentIdentity
    last_seen: datetime


class ImplicitSessions:
    def __init__(self, core: GatewayCore, clock: Clock, idle_seconds: float = IDLE_SECONDS) -> None:
        self._core, self._clock, self.idle_seconds = core, clock, idle_seconds
        self._sessions: dict[str, _Session] = {}
        self._lock = anyio.Lock()

    def counts(self) -> dict[str, int]:
        return {"open": len(self._sessions)}

    async def open_for(self, identity: AgentIdentity) -> TaskRecord | types.CallToolResult:
        """The open task of the credential's session, opening one when there is none."""
        from .core import LedgerUnavailable, TaskRefused  # circular at import time

        async with self._lock:
            now = self._clock.now()
            session = self._sessions.get(identity.token_id)
            if session is not None and self._stale(session, now):
                await self._end(session, "idle")
                session = None
            if session is None:
                try:
                    grant = await self._core.start_task(
                        identity.agent_id, identity.role, mode="implicit"
                    )
                except TaskRefused as exc:
                    return error_result(exc.code, str(exc))
                except LedgerUnavailable:
                    return error_result(ErrorCode.UPSTREAM_UNAVAILABLE, "the ledger is unavailable")
                assert grant is not None
                session = _Session(grant.task_id, identity, now)
                self._sessions[identity.token_id] = session
            session.last_seen = now
            task = self._core.tasks.get(session.task_id)
            assert task is not None
            return task

    async def record_listing(
        self, identity: AgentIdentity, protocol_version: str, tools: Sequence[types.Tool]
    ) -> None:
        """Log `tools/list` under the session's task."""
        opened = await self.open_for(identity)
        if isinstance(opened, types.CallToolResult):
            return
        core = self._core
        call_id = core.mint("call")
        listing = [tool.model_dump(by_alias=True, mode="json", exclude_none=True) for tool in tools]
        head = events.tool_call(
            call_id=call_id,
            tool=LIST_TOOL,
            args_hash=stable_hash({}),
            protocol_version=protocol_version,
            effect_class=None,
            read_only=True,
            decision="allow",
        )
        tail = events.tool_result(
            call_id=call_id,
            tool=LIST_TOOL,
            status="ok",
            error_code=None,
            result_hash=stable_hash(listing),
            derived_from=(),
        )
        pending = [
            PendingEvent(kind, payload, opened.agent_id, opened.task_id, opened.epoch)
            for kind, payload in (("tool_call", head), ("tool_result", tail))
        ]
        from .core import LedgerUnavailable

        try:
            async with core.commit_lock:
                refs = await core.append_locked(pending)
        except LedgerUnavailable:
            return
        core.note_action(opened.agent_id, opened.role, refs[-1].seq)

    async def sweep(self) -> list[str]:
        """End the sessions whose token expired or that have been idle too long."""
        ended: list[str] = []
        async with self._lock:
            now = self._clock.now()
            for session in list(self._sessions.values()):
                reason = "token expired" if self._expired(session, now) else None
                if reason is None and self._stale(session, now):
                    reason = "idle"
                if reason is not None:
                    await self._end(session, reason)
                    ended.append(session.task_id)
        return ended

    async def close(self) -> list[str]:
        """End every session (gateway shutdown)."""
        async with self._lock:
            ended = [session.task_id for session in self._sessions.values()]
            for session in list(self._sessions.values()):
                await self._end(session, "gateway shutdown")
        return ended

    def _expired(self, session: _Session, now: datetime) -> bool:
        return session.identity.expires_at <= int(now.timestamp())

    def _stale(self, session: _Session, now: datetime) -> bool:
        idle = (now - session.last_seen).total_seconds()
        return idle >= self.idle_seconds or self._expired(session, now)

    async def _end(self, session: _Session, reason: str) -> None:
        from .core import LedgerUnavailable

        self._sessions.pop(session.identity.token_id, None)
        stub = AgentIdentity(
            session.identity.agent_id,
            session.identity.role,
            session.task_id,
            session.identity.token_id,
            session.identity.expires_at,
        )
        try:
            await self._core.end_task(stub, "ok", f"implicit session ended: {reason}")
        except (KeyError, LedgerUnavailable):
            logger.warning("implicit task not ended", extra={"task_id": session.task_id})
