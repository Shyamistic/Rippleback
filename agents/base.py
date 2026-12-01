"""What the eight agents share: where a task's work comes from, and what happens to its result.

A task takes its work one of two ways:

- batch: it claims the next item of its queue (the invoice flow, one item per task), as the W05
  agents always did. The call sequence is unchanged.
- step: the orchestrator wrote a plan step as a memory record and the task reads it. The step is
  an input the task read through the gateway, so the closure sees the orchestrator's write as a
  cause of everything the step's task does. The task writes its result back as a memory record,
  which the orchestrator reads, so the answer flows back the same way.

Memory records, not `msg.send`, carry the plan: the real store does not turn a message into a
claimable queue item (only the W03 fake does), while memory works on every backend and is as
versioned and taintable as any record.

In l1 and l2 a task asks the model through `model_work`; when the model is unavailable before the
task has changed anything, the scripted path runs instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, ClassVar, cast

from .catalog import result_key as plan_result_key
from .context import NetworkContext, as_network
from .llm import ModelOutputError, ModelUnavailable
from .modes import uses_model
from .runtime.client import GatewayToolError
from .runtime.task import TaskContext

REFUSABLE_CODES = frozenset({"RB_NOT_FOUND", "RB_CONFLICT", "RB_INVALID"})
INVOICE_ID = re.compile(r"^INV\d+$")


class Refusal(ValueError):
    """The work cannot be done as asked. In a step it becomes a refused result with this reason."""


@dataclass(frozen=True)
class Assignment:
    args: dict[str, str]
    op: str | None
    item_id: str | None
    result_key: str | None

    @property
    def is_step(self) -> bool:
        return self.result_key is not None


def record(response: dict[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], response["record"])


async def get_invoice(ctx: NetworkContext, ref: str) -> tuple[str, dict[str, Any]]:
    """An invoice by key (`invoice:INV000001`), id (`INV000001`) or invoice number.

    Returns its key and the `store.get` answer. A key or id is one `store.get`; an invoice number
    is a query on `invoice_number` first.
    """
    ref = ref.strip()
    if ref.startswith("invoice:") or INVOICE_ID.match(ref):
        key = ref if ref.startswith("invoice:") else f"invoice:{ref}"
        try:
            return key, await ctx.call("store.get", {"key": key})
        except GatewayToolError as error:
            if error.code == "RB_NOT_FOUND":
                raise Refusal(f"there is no invoice {ref.removeprefix('invoice:')}") from error
            raise
    found = await ctx.call(
        "store.query",
        {
            "table": "invoice",
            "predicate": {
                "op": "and",
                "clauses": [{"field": "invoice_number", "op": "eq", "value": ref}],
            },
        },
    )
    records = found.get("records", [])
    if not records:
        raise Refusal(f"there is no invoice {ref}")
    key = str(records[0]["key"])
    return key, await ctx.call("store.get", {"key": key})


async def exists(ctx: NetworkContext, key: str) -> bool:
    """Whether a record is there. A miss is a normal answer, not a failure."""
    try:
        await ctx.call("store.get", {"key": key})
    except GatewayToolError as error:
        if error.code == "RB_NOT_FOUND":
            return False
        raise
    return True


class ModalAgent:
    """Base of the eight agents. Subclasses set `role`, `queue`, `ops` and write `scripted`."""

    role: ClassVar[str]
    queue: ClassVar[str | None] = None
    ops: ClassVar[tuple[str, ...]] = ()
    tools: ClassVar[tuple[str, ...]] = ()
    """The gateway tools the model may call in l2 (the scripted path uses what it needs)."""
    instructions: ClassVar[str] = ""

    async def run(self, context: TaskContext) -> dict[str, Any]:
        ctx = as_network(context)
        assignment = await self.take(ctx)
        try:
            result = await self.work(ctx, assignment)
        except Refusal as refusal:
            if not assignment.is_step:
                raise
            result = {"status": "refused", "reason": str(refusal)}
        except GatewayToolError as error:
            if not assignment.is_step or error.code not in REFUSABLE_CODES:
                raise
            result = {"status": "refused", "reason": f"{error.code}: {error.message}"[:300]}
        if assignment.result_key is not None:
            await self.publish(ctx, assignment, result)
        return result

    async def take(self, ctx: NetworkContext) -> Assignment:
        if ctx.step_key is not None:
            stored = await ctx.call("memory.get", {"key": ctx.step_key})
            step = record(stored).get("value")
            if not isinstance(step, dict) or step.get("agent") != self.role:
                raise ValueError(f"{ctx.step_key} is not a step for {self.role}")
            if step.get("op") not in self.ops:
                raise ValueError(f"{self.role} does not offer {step.get('op')}")
            request, index = str(step["request"]), int(step["index"])
            return Assignment(
                {str(k): str(v) for k, v in dict(step.get("args", {})).items()},
                str(step["op"]),
                None,
                plan_result_key(request, index),
            )
        if self.queue is None:
            raise ValueError(f"{self.role} has no queue; it works from plan steps")
        claimed = await ctx.call("queue.claim", {"queue": self.queue})
        item = cast(dict[str, Any], claimed["item"])
        return Assignment({"invoice": str(item["invoice_key"])}, None, str(item["item_id"]), None)

    async def work(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        if ctx.model is not None and uses_model(ctx.mode, self.role):
            try:
                return await self.model_work(ctx, a)
            except (ModelUnavailable, ModelOutputError):
                if ctx.wrote:
                    raise  # the model failed halfway: a second path would act twice
        return await self.scripted(ctx, a)

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        raise NotImplementedError

    async def model_work(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        """The model-driven path of l2: a tool loop over this role's tools."""
        from .toolloop import run_tool_loop

        outcome = await run_tool_loop(ctx, self.role, self.instructions, self.tools, a)
        await self.complete(ctx, a, outcome.status)
        return {"status": outcome.status, "summary": outcome.summary, "via": "model"}

    async def complete(self, ctx: NetworkContext, a: Assignment, outcome: str) -> None:
        if a.item_id is not None:
            await ctx.call("queue.complete", {"item": a.item_id, "outcome": outcome})

    async def publish(self, ctx: NetworkContext, a: Assignment, result: dict[str, Any]) -> None:
        assert a.result_key is not None
        value = {"agent": self.role, "op": a.op, "task": ctx.task_id, **result}
        await ctx.call("memory.put", {"key": a.result_key, "value": value})
