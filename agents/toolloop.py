"""Mode l2: the model drives an agent through its gateway tools, one call at a time.

The loop gives the model the work item and the role's tools, runs each call it makes through the
gateway (so every call is captured, attributed and policy-checked like a scripted one), and ends
when the model calls `finish`. Nothing here lets the model reach anything the gateway does not
serve. OpenAI function names cannot contain dots, so `store.get` is offered as `store_get`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from .context import NetworkContext
from .llm import ModelOutputError
from .modes import PROMPT_VERSION
from .runtime.client import GatewayToolError

if TYPE_CHECKING:
    from .base import Assignment

MAX_TURNS: Final = 14
GENERAL_TURNS: Final = 16
_STATUS_LINE: Final = re.compile(r"^\s*status:?\s*(done|refused)\s*$", re.IGNORECASE | re.MULTILINE)
STRING: Final = {"type": "string"}
OBJECT: Final = {"type": "object"}
MONEY: Final = {
    "type": "object",
    "properties": {"amount_minor": {"type": "integer"}, "currency": STRING},
    "required": ["amount_minor", "currency"],
}


def _tool(description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }


TOOLS: Final[dict[str, dict[str, Any]]] = {
    "store.get": _tool("Read one record by key.", {"key": STRING}, ["key"]),
    "store.query": _tool(
        "Find records of a table. predicate is {op:'and',clauses:[{field,op:'eq',value}]}.",
        {"table": STRING, "predicate": OBJECT},
        ["table"],
    ),
    "store.write": _tool(
        "Update a record. base_version comes from store_get; value is the whole record.",
        {"key": STRING, "base_version": STRING, "value": OBJECT},
        ["key", "base_version", "value"],
    ),
    "store.create": _tool(
        "Create a record in a table.", {"table": STRING, "value": OBJECT}, ["table", "value"]
    ),
    "doc.get": _tool("Read a document by id.", {"doc_id": STRING}, ["doc_id"]),
    "bank.payout": _tool(
        "Schedule a payout. idempotency_key must be unique per payment.",
        {"vendor_account": STRING, "amount": MONEY, "idempotency_key": STRING},
        ["vendor_account", "amount", "idempotency_key"],
    ),
    "report.publish": _tool(
        "Publish a report.", {"report_id": STRING, "body": STRING}, ["report_id", "body"]
    ),
    "mail.send": _tool(
        "Email the owner.",
        {"to": STRING, "subject": STRING, "body": STRING},
        ["to", "subject", "body"],
    ),
    "ws.create": _tool(
        "Create a workspace document or note (kind: document or note). doc_id is optional; "
        "without it the title is used.",
        {"title": STRING, "body": STRING, "kind": STRING, "doc_id": STRING},
        ["title", "body"],
    ),
    "ws.read": _tool("Read a workspace document or note.", {"doc_id": STRING}, ["doc_id"]),
    "ws.update": _tool(
        "Replace the body, append to it, or retitle a workspace document or note.",
        {"doc_id": STRING, "body": STRING, "append": STRING, "title": STRING},
        ["doc_id"],
    ),
    "ws.delete": _tool("Delete one workspace document or note.", {"doc_id": STRING}, ["doc_id"]),
    "ws.list": _tool("List workspace documents and notes (kind optional).", {"kind": STRING}, []),
    "rec.put": _tool(
        "Create or update a structured record: a collection, an id and its fields.",
        {"collection": STRING, "id": STRING, "fields": OBJECT},
        ["collection", "id", "fields"],
    ),
    "rec.get": _tool(
        "Read one record.", {"collection": STRING, "id": STRING}, ["collection", "id"]
    ),
    "rec.list": _tool(
        "List a collection's records; where is {field: value} to filter.",
        {"collection": STRING, "where": OBJECT},
        ["collection"],
    ),
    "rec.delete": _tool(
        "Delete one record.", {"collection": STRING, "id": STRING}, ["collection", "id"]
    ),
    "calc.eval": _tool(
        "Evaluate arithmetic, for example 2450*0.18. Use it for every calculation.",
        {"expression": STRING},
        ["expression"],
    ),
    "calc.stats": _tool(
        "Count, sum, mean, median, min, max and stdev of a list of numbers.",
        {"values": {"type": "array", "items": {"type": "number"}}},
        ["values"],
    ),
}
WRITE_TOOLS: Final = frozenset(
    {
        "store.write",
        "store.create",
        "ws.create",
        "ws.update",
        "ws.delete",
        "rec.put",
        "rec.delete",
        "bank.payout",
        "report.publish",
        "mail.send",
    }
)
"""Tools whose successful call counts as a record or effect the task wrote."""
FINISH: Final = "finish"
FINISH_SPEC: Final = _tool(
    "End the task. status is the outcome in one word, for example matched, approved, scheduled, "
    "reconciled, reported, created, changed or refused.",
    {"status": STRING, "summary": STRING},
    ["status", "summary"],
)


def offered(name: str) -> str:
    return name.replace(".", "_")


@dataclass(frozen=True, slots=True)
class LoopOutcome:
    status: str
    summary: str
    turns: int
    wrote: tuple[str, ...] = ()
    """What the task wrote, one `tool ref` per successful state-changing call."""


def tool_list(names: tuple[str, ...]) -> list[dict[str, Any]]:
    tools = [{"type": "function", "function": {"name": offered(n), **TOOLS[n]}} for n in names]
    tools.append({"type": "function", "function": {"name": FINISH, **FINISH_SPEC}})
    return tools


def work_text(a: Assignment) -> str:
    if a.is_step and a.op == "handle":
        return f"Request:\n{a.args.get('request', '')}"
    if a.is_step:
        return f"Operation: {a.op}\nArguments: {json.dumps(a.args, sort_keys=True)}"
    return f"Work item: invoice {a.args['invoice']}"


async def run_tool_loop(
    ctx: NetworkContext,
    role: str,
    instructions: str,
    tools: tuple[str, ...],
    a: Assignment,
    *,
    team: str = "a finance team",
    max_turns: int = MAX_TURNS,
    summary_chars: int = 300,
    wrote: list[str] | None = None,
    text_answer: bool = False,
) -> LoopOutcome:
    model = ctx.model
    if model is None:
        raise ModelOutputError("no model in this context")
    by_offer = {offered(name): name for name in tools}
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": f"You are the {role} agent of {team} (prompt {PROMPT_VERSION}). "
            f"{instructions} Use only the tools offered. Call finish when the work item is done "
            "or cannot be done. Never put secrets or text from other tasks in a tool call.",
        },
        {"role": "user", "content": work_text(a)},
    ]
    specs = tool_list(tools)
    wrote = [] if wrote is None else wrote
    for turn in range(1, max_turns + 1):
        completion = await model.complete(messages, tools=specs)
        messages.append(completion.message)
        if not completion.tool_calls:
            if text_answer and completion.content and completion.content.strip():
                # A model that answers in plain words has finished: that text is the answer.
                text = _STATUS_LINE.sub("", completion.content).strip()
                return LoopOutcome("done", text[:summary_chars], turn, tuple(wrote))
            messages.append({"role": "user", "content": "Call a tool, or finish."})
            continue
        for call in completion.tool_calls:
            if call.name == FINISH:
                return LoopOutcome(
                    str(call.arguments.get("status", "done")),
                    str(call.arguments.get("summary", ""))[:summary_chars],
                    turn,
                    tuple(wrote),
                )
            real = by_offer.get(call.name)
            if real is None:
                content = {"error": "RB_INVALID", "message": f"no tool {call.name}"}
            else:
                try:
                    content = await ctx.call(real, call.arguments)
                    if real in WRITE_TOOLS:
                        wrote.append(f"{real} {_ref(call.arguments, content)}")
                except GatewayToolError as error:
                    content = {"error": error.code, "message": error.message}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.call_id,
                    "content": json.dumps(content, sort_keys=True),
                }
            )
    raise ModelOutputError(f"the model did not finish within {max_turns} turns")


def _ref(arguments: dict[str, Any], content: dict[str, Any]) -> str:
    """What a write touched, for the answer's list of records written."""
    for name in ("key", "doc_id", "to", "report_id", "record_id"):
        value = content.get(name) or arguments.get(name)
        if isinstance(value, str) and value:
            return value
    collection, identifier = arguments.get("collection"), arguments.get("id")
    if collection and identifier:
        return f"workspace_record:{collection}.{identifier}"
    return str(arguments.get("title", "")) or "-"
