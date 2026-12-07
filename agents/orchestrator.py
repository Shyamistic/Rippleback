"""The orchestrator: takes a sealed prompt, plans it into agent tasks and reports a result.

One orchestrator task is one sealed prompt (the gateway's intake starts it). It plans, then for
each step writes the step as a memory record, asks the dispatcher to run a task of the named
agent on it, and reads the step's result record back. Everything it learns about a step it learns
through the gateway, so the closure sees the whole chain from the prompt to the last effect.

How a prompt ends:
- done: every step completed, or was found already done.
- cannot_do: the request is outside the agents' tools, lacks a detail, or a step was refused (a
  missing second source, an invoice that does not exist). The answer says why in plain words.
- limit_reached: the model is needed and not available (the spend cap is used up, or the provider
  cannot be reached). The answer starts with `limit_reached`. Scripted mode never ends here.
- error: a step failed technically (fenced, quarantined, a crash). The answer names the step.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Final

from .base import record
from .catalog import Step, plan_key, result_key
from .context import NetworkContext, as_network
from .llm import ModelOutputError, ModelUnavailable
from .modes import Mode
from .planner import RULES_MARK, Planned, plan_with_model, plan_with_rules
from .runtime.client import GatewayToolError
from .runtime.task import TaskContext

STOP_STATUSES: Final = frozenset({"refused", "mismatch", "error"})
HELD_CODES: Final = frozenset({"RB_HELD", "RB_QUARANTINED", "RB_FENCED"})
"""A call the gateway held, refused for a quarantine or fenced: a plain answer, not a trace."""
OUTCOMES: Final = ("done", "cannot_do", "limit_reached", "error")


@dataclass(frozen=True, slots=True)
class Dispatched:
    """What the dispatcher reports about the task it ran for a step."""

    task_id: str | None
    error: str | None = None


Dispatch = Callable[[str, str], Awaitable[Dispatched]]
"""(agent role, step key) -> the task that ran. It raises nothing: a failure is `error`."""


class OrchestratorAgent:
    role: ClassVar[str] = "orchestrator"

    def __init__(self, dispatch: Dispatch | None = None) -> None:
        self.dispatch = dispatch

    async def run(self, context: TaskContext) -> dict[str, Any]:
        ctx = as_network(context)
        if ctx.prompt is None:
            raise ValueError("the orchestrator needs a sealed prompt")
        try:
            planned = await self._plan(ctx, ctx.prompt)
            if isinstance(planned, dict):
                result = planned
            elif planned.kind == "cannot_do":
                result = _result("cannot_do", planned.reason, planned.planner, ctx)
            else:
                result = await self._execute(ctx, planned)
        except GatewayToolError as error:
            if error.code not in HELD_CODES:
                raise
            result = _result("cannot_do", _held_text(error), "monitor", ctx)
        await self._remember(ctx, result)
        return result

    async def _plan(self, ctx: NetworkContext, prompt: str) -> Planned | dict[str, Any]:
        if prompt.startswith(RULES_MARK):
            # A prompt the fault injector wrote is planned by the rules in every mode: a judge's
            # fault must apply the same way each time, whatever the model would make of it.
            return plan_with_rules(prompt.removeprefix(RULES_MARK))
        if ctx.mode is Mode.SCRIPTED:
            return plan_with_rules(prompt)
        if ctx.model is None:
            return _result(
                "limit_reached",
                "limit_reached: the model is not reachable from here, and a free-form request "
                "needs it.",
                "model",
                ctx,
            )
        try:
            return await plan_with_model(ctx.model, prompt)
        except ModelUnavailable as error:
            return _result("limit_reached", _limit_text(error), "model", ctx)
        except ModelOutputError:
            return _result(
                "cannot_do",
                "I could not turn the request into a plan the team can run.",
                "model",
                ctx,
            )

    async def _execute(self, ctx: NetworkContext, planned: Planned) -> dict[str, Any]:
        if self.dispatch is None:
            raise ValueError("the orchestrator has no dispatcher")
        request = ctx.task_id
        steps: list[dict[str, Any]] = []
        summaries: list[str] = []
        for index, step in enumerate(planned.steps):
            outcome = await self._run_step(ctx, request, index, step)
            steps.append(outcome)
            if outcome["status"] == "error":
                return _result(
                    "error",
                    f"Step {index + 1} ({step.agent}.{step.op}) failed: {outcome['reason']}",
                    planned.planner,
                    ctx,
                    steps,
                )
            if outcome["status"] == "limit_reached":
                return _result(
                    "limit_reached",
                    f"limit_reached: {outcome.get('summary', '')}",
                    planned.planner,
                    ctx,
                    steps,
                )
            if outcome["status"] in STOP_STATUSES:
                reason = outcome.get("reason") or outcome.get("summary") or "it was refused"
                if step.agent == "assistant":
                    reason = outcome.get("summary") or reason
                    text = str(reason)
                else:
                    text = (
                        f"Stopped at step {index + 1} ({step.agent}.{step.op}): "
                        f"{str(reason).rstrip('.')}. {next_step(str(reason))}"
                    )
                return _result(
                    "cannot_do",
                    text,
                    planned.planner,
                    ctx,
                    steps,
                )
            summaries.append(str(outcome.get("summary", "")))
        answer = " ".join(s for s in dict.fromkeys(summaries) if s) or "Done."
        return _result("done", answer, planned.planner, ctx, steps)

    async def _run_step(
        self, ctx: NetworkContext, request: str, index: int, step: Step
    ) -> dict[str, Any]:
        assert self.dispatch is not None
        base = {"agent": step.agent, "op": step.op, "index": index}
        key = plan_key(request, index)
        await ctx.call(
            "memory.put",
            {"key": key, "value": {**step.as_dict(), "request": request, "index": index}},
        )
        ran = await self.dispatch(step.agent, key)
        if ran.error is not None:
            return {**base, "status": "error", "reason": ran.error, "task": ran.task_id}
        try:
            stored = await ctx.call("memory.get", {"key": result_key(request, index)})
        except GatewayToolError as error:
            return {
                **base,
                "status": "error",
                "reason": f"no result: {error.code}",
                "task": ran.task_id,
            }
        value = record(stored).get("value")
        if not isinstance(value, dict):
            return {
                **base,
                "status": "error",
                "reason": "the result is not readable",
                "task": ran.task_id,
            }
        keep = ("status", "summary", "reason", "task", "read_by", "wrote")
        return {**base, **{k: value[k] for k in keep if k in value}}

    async def _remember(self, ctx: NetworkContext, result: dict[str, Any]) -> None:
        """The answer, as a record the requester's side can read back (`result.<task id>`)."""
        await ctx.call("memory.put", {"key": f"result.{ctx.task_id}", "value": result})


def _held_text(error: GatewayToolError) -> str:
    if error.code == "RB_QUARANTINED":
        why = "an agent on the path is quarantined while an incident is open"
    elif error.code == "RB_FENCED":
        why = "the records it needs are fenced while a repair runs"
    else:
        why = "the monitor held a step of it for review"
    return f"This request was stopped: {why}. Nothing further was changed. ({error.code})"


def _limit_text(error: ModelUnavailable) -> str:
    if error.kind == "limit_reached":
        return (
            error.message
            if error.message.startswith("limit_reached")
            else (f"limit_reached: {error.message}")
        )
    return f"limit_reached: the model is not reachable right now ({error.kind})."


NEXT_STEPS: Final = (
    (
        r"goods receipt|goods_receipt",
        "Record the goods receipt for this invoice's purchase order so its accepted amount equals "
        "the invoice amount, then ask again.",
    ),
    (
        r"purchase order|\bPO\b",
        "Record the purchase order for this invoice first, then ask again.",
    ),
    (
        r"quarantin",
        "That agent is quarantined: release it with release_agent, or wait for its repair to "
        "finish, then ask again.",
    ),
    (r"fenced|fence", "A repair is running on that work: wait for it to finish, then ask again."),
    (
        r"no invoice|not found|unknown invoice|unknown vendor",
        "Check the invoice or vendor number against the seeded records, then ask again.",
    ),
)


def next_step(reason: str) -> str:
    """What the person can do next, from the refusal's own words (one plain sentence)."""
    for pattern, advice in NEXT_STEPS:
        if re.search(pattern, reason, re.IGNORECASE):
            return advice
    return "Change the request, or ask me what is missing."


def _result(
    outcome: str,
    answer: str,
    planner: str,
    ctx: NetworkContext,
    steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    written = [w for s in steps or [] for w in s.get("wrote", [])]
    for w in written:
        if outcome == "done" and w.startswith("mail.send "):
            to = w.split()[1]
            answer = (
                f"{answer}\n\nThe email to {to} is prepared and held in the outbox for release; "
                "nothing has left yet."
            )
            break
    if written and outcome == "done":
        answer = f"{answer}\n\nRecorded by the system: {'; '.join(written)}."
    return {
        "outcome": outcome,
        "answer": answer,
        "records_written": written,
        "steps": steps or [],
        "planner": planner,
        "mode": str(ctx.mode),
        "prompt_sha256": hashlib.sha256((ctx.prompt or "").encode()).hexdigest(),
    }
