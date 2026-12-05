"""The path of one tool call through the gateway (contracts/tools.md section 8).

`tool_call` (with the final decision), then the tool's own events, then `tool_result`, appended as
one group under the commit lock. For a call that is not read-only the lock is held from `pre`
until the append, so a fence installed under the same lock is never raced (Theorem 4).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

import mcp_types as types

from . import events
from .capture import Caller, Capture, capture_trusted, capture_untrusted, result_json, stable_hash
from .errors import ErrorCode, error_result
from .events import PendingEvent
from .policy import (
    Action,
    CallView,
    Decision,
    ResultView,
    Signal,
    Strength,
    ToolEvent,
    combine,
    refusal_code,
)
from .registry import ToolEntry
from .tasks import TaskRecord
from .upstream import UpstreamError

if TYPE_CHECKING:
    from .core import GatewayCore

logger = logging.getLogger(__name__)

Status = Literal["ok", "error"]


@dataclass(slots=True)
class _Call:
    call_id: str
    task: TaskRecord
    tool: str
    args: dict[str, Any]
    args_hash: str
    protocol_version: str
    entry: ToolEntry | None


class _Client:
    """Whether the client still waits for the call. Set when its wait is cancelled."""

    __slots__ = ("gone",)

    def __init__(self) -> None:
        self.gone = False


class CallPipeline:
    def __init__(self, core: GatewayCore) -> None:
        self.core = core
        self._inflight: set[asyncio.Future[Any]] = set()

    async def run(
        self,
        task: TaskRecord,
        tool: str,
        arguments: Mapping[str, Any],
        protocol_version: str,
        request_meta: Mapping[str, Any] | None,
    ) -> tuple[types.CallToolResult, float]:
        """Run one call. Returns the agent-facing result and the seconds spent upstream."""
        core = self.core
        args = dict(arguments)
        call = _Call(
            core.mint("call"),
            task,
            tool,
            args,
            stable_hash(args),
            protocol_version,
            core.registry.get(tool),
        )
        if call.entry is None:
            denied = Decision.deny(f"no tool named {tool}", code=ErrorCode.NOT_FOUND)
            return await self._refuse(call, denied), 0.0
        signals: list[Signal] = []
        if request_meta and "rippleback" in request_meta:
            signals.append(
                Signal("gateway.inbound", Strength.SOFT, "agent sent _meta.rippleback; dropped")
            )
        view = self._view(call, call.entry, signals)
        builtin = Decision()
        if not call.entry.classified:
            builtin = Decision.hold(
                "the tool is not classified; an operator must classify it first",
                code=ErrorCode.UNCLASSIFIED_EFFECT,
            )
        if call.entry.tool_class.read_only:
            pre = combine([builtin, await core.policy.pre(view)])
            if pre.action is not Action.ALLOW:
                return await self._refuse(call, pre), 0.0
            t0 = core.timer()
            outcome = await self._forward(call, call.entry)
            upstream = core.timer() - t0
            async with core.commit_lock:
                return await self._finish(call, view, pre, outcome, read_only=True), upstream
        # A call that changes something runs, from the commit lock to its events, as one task that
        # a client that gives up cannot cancel (D00-68). Either the client left before the call was
        # forwarded and nothing happened, or the call is fully recorded before the lock is freed,
        # so no stop (which takes the lock) returns while a call it covers is half done.
        client = _Client()
        work = asyncio.ensure_future(self._write_call(call, view, builtin, client))
        self._inflight.add(work)
        work.add_done_callback(self._settled)
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            client.gone = True
            raise

    def _settled(self, work: asyncio.Future[Any]) -> None:
        self._inflight.discard(work)
        if not work.cancelled() and work.exception() is not None:
            logger.error("call failed after its client left", exc_info=work.exception())

    async def _write_call(
        self, call: _Call, view: CallView, builtin: Decision, client: _Client
    ) -> tuple[types.CallToolResult, float]:
        core = self.core
        assert call.entry is not None
        async with core.commit_lock:
            pre = combine([builtin, await core.policy.pre(view)])
            if pre.action is not Action.ALLOW:
                return await self._refuse(call, pre, locked=True), 0.0
            if client.gone:  # the point of no return: before it, a client that left costs nothing
                return error_result(ErrorCode.UPSTREAM_UNAVAILABLE, "the client gave up"), 0.0
            t0 = core.timer()
            outcome = await self._forward(call, call.entry)
            upstream = core.timer() - t0
            return await self._finish(call, view, pre, outcome, read_only=False), upstream

    def _view(self, call: _Call, entry: ToolEntry, signals: list[Signal]) -> CallView:
        task = call.task
        return CallView(
            call_id=call.call_id,
            agent_id=task.agent_id,
            role=task.role,
            task_id=task.task_id,
            epoch=task.epoch,
            tool=call.tool,
            arguments=MappingProxyType(call.args),
            args_hash=call.args_hash,
            effect_class=entry.tool_class.effect_class,
            read_only=entry.tool_class.read_only,
            risk=entry.tool_class.risk,
            protocol_version=call.protocol_version,
            signals=tuple(signals),
            config_version=task.config_version,
        )

    async def _forward(self, call: _Call, entry: ToolEntry) -> Capture | UpstreamError:
        task, core = call.task, self.core
        caller_meta = None
        if entry.trusted:
            caller_meta = {
                "agent_id": task.agent_id,
                "task_id": task.task_id,
                "role": task.role,
                "call_id": call.call_id,
                "epoch": task.epoch,
            }
            if call.tool == "queue.claim":
                # The store must not hand out an item an open fence holds (D00-60). Computed under
                # the commit lock, the same one an install takes, so the fence cannot move.
                fenced = core.containment.claim_exclusions(task.epoch)
                if fenced:
                    caller_meta["fenced"] = fenced
        try:
            result = await core.upstreams.get(entry.upstream).call(
                call.tool, call.args, caller_meta
            )
        except UpstreamError as exc:
            return exc
        caller = Caller(task.agent_id, task.task_id, call.call_id)
        if entry.trusted:
            return capture_trusted(result, entry, caller, call.args, core.mint)
        return capture_untrusted(result, entry, caller, call.args, core.mint)

    async def _finish(
        self,
        call: _Call,
        view: CallView,
        pre: Decision,
        outcome: Capture | UpstreamError,
        *,
        read_only: bool,
    ) -> types.CallToolResult:
        if isinstance(outcome, UpstreamError):
            logger.warning("tool server call failed", extra=_log(call, error=str(outcome)))
            result = error_result(outcome.code, str(outcome))
            await self._commit(call, pre, (), result, "error", outcome.code.value)
            return result
        if outcome.fatal is not None:
            logger.error("unusable Rippleback metadata", extra=_log(call, error=outcome.fatal))
            code = ErrorCode.UPSTREAM_UNAVAILABLE
            result = error_result(code, f"unusable tool result: {outcome.fatal}")
            await self._commit(
                call, pre, () if read_only else outcome.events, result, "error", code.value
            )
            return result
        if outcome.document is not None:
            self.core.documents.put(outcome.document, source=f"tool:{call.tool}")
        rview = ResultView(
            is_error=outcome.is_error,
            error_code=outcome.error_code,
            events=outcome.events,
            derived_from=outcome.derived_from,
            result=outcome.result_json,
            result_hash=outcome.result_hash,
            signals=outcome.signals,
        )
        final = combine([pre, await self.core.policy.post(view, rview)])
        if final.action is Action.ALLOW:
            status: Status = "error" if outcome.is_error else "ok"
            await self._commit(
                call,
                final,
                outcome.events,
                outcome.result,
                status,
                outcome.error_code,
                derived=outcome.derived_from,
                result_hash=outcome.result_hash,
            )
            return outcome.result
        result = self._decided(final, call.task.agent_id)
        kept = () if read_only else outcome.events
        await self._commit(
            call, final, kept, result, "error", _code(result), derived=final.derived_from
        )
        return result

    def _decided(self, decision: Decision, agent_id: str) -> types.CallToolResult:
        if decision.action is Action.QUARANTINE:
            self.core.tokens.suspend(agent_id)
        code = refusal_code(decision)
        reason = decision.reason or f"the call was refused ({decision.action.value})"
        if decision.action is Action.HOLD:
            return error_result(code, reason, queued=False)
        return error_result(code, reason)

    async def _refuse(
        self, call: _Call, decision: Decision, *, locked: bool = False
    ) -> types.CallToolResult:
        result = self._decided(decision, call.task.agent_id)
        if locked:
            await self._commit(
                call, decision, (), result, "error", _code(result), derived=decision.derived_from
            )
        else:
            async with self.core.commit_lock:
                await self._commit(
                    call,
                    decision,
                    (),
                    result,
                    "error",
                    _code(result),
                    derived=decision.derived_from,
                )
        return result

    async def _commit(
        self,
        call: _Call,
        decision: Decision,
        tool_events: Sequence[ToolEvent],
        result: types.CallToolResult,
        status: Status,
        code: str | None,
        *,
        derived: Sequence[str] = (),
        result_hash: str | None = None,
    ) -> None:
        task, entry = call.task, call.entry
        head = events.tool_call(
            call_id=call.call_id,
            tool=call.tool,
            args_hash=call.args_hash,
            protocol_version=call.protocol_version,
            effect_class=entry.tool_class.effect_class.value if entry else None,
            read_only=entry.tool_class.read_only if entry else False,
            decision=decision.action.value,
        )
        tail = events.tool_result(
            call_id=call.call_id,
            tool=call.tool,
            status=status,
            error_code=code,
            result_hash=result_hash or stable_hash(result_json(result)),
            derived_from=derived,
        )
        body: list[tuple[str, Mapping[str, Any]]] = [("tool_call", head)]
        body += [(event.kind, event.payload) for event in tool_events]
        body.append(("tool_result", tail))
        body += [("alert", alert) for alert in decision.alerts]
        pending = [PendingEvent(k, p, task.agent_id, task.task_id, task.epoch) for k, p in body]
        refs = await self.core.append_locked(pending)
        self.core.note_action(task.agent_id, task.role, refs[-1].seq)
        if self.core.call_journal is not None:
            # tool_call is first; tool_result follows the tool's own events (alerts come after).
            self.core.call_journal.record(
                task, call.tool, call.args, result, refs[0].seq, refs[len(tool_events) + 1].seq
            )
        logger.debug("call", extra=_log(call, decision=decision.action.value, status=status))


def _code(result: types.CallToolResult) -> str | None:
    content = result.structured_content
    code = content.get("error") if isinstance(content, dict) else None
    return code if isinstance(code, str) else None


def _log(call: _Call, **extra: object) -> dict[str, object]:
    return {"call_id": call.call_id, "task_id": call.task.task_id, "tool": call.tool, **extra}
