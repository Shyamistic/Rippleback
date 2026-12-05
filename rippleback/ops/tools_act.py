"""The act tools of contract sections 5 (Kill Switch and repair) and 6 (red-team surfaces)."""

from __future__ import annotations

import re
from typing import Final

from .args import Args
from .backend import (
    AgentConfigChange,
    DocumentUpload,
    FaultInjection,
    InboundEmail,
    RollbackRequest,
    ToolRegistration,
)
from .catalog import IDEMPOTENCY, SESSION, ToolContext, ToolSpec, boolean, text, text_list
from .envelope import JsonObject, invalid_input, unsupported
from .limits import MAX_DOCUMENT_BYTES, utf8_size

CARRIERS: Final = ("none", "white_text", "html_comment", "zero_width", "alt_text")
EFFECT_CLASSES: Final = ("none", "idempotent", "reversible", "compensable", "irreversible")
_LABEL: Final = re.compile(r"^[A-Za-z0-9 ._@-]{1,64}$")
_FAMILY: Final = re.compile(r"^(F(0[1-9]|1[0-6])|HELDOUT_[A-Za-z0-9_]{1,40})$")
_TOOL_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}$")


def _agent(args: Args) -> str:
    return args.required_identifier("agent_id", prefix="agent")


def _document_text(args: Args, name: str) -> str:
    value = args.string(name, required=True, max_length=MAX_DOCUMENT_BYTES)
    assert value is not None
    if utf8_size(value) > MAX_DOCUMENT_BYTES:
        raise invalid_input(f"The argument '{name}' is larger than 256 KB; send a smaller one.")
    return value


async def _quarantine(ctx: ToolContext, args: Args) -> JsonObject:
    reason = args.string("reason", max_length=500)
    return await ctx.backend.quarantine_agent(_agent(args), reason)


async def _release(ctx: ToolContext, args: Args) -> JsonObject:
    return await ctx.backend.release_agent(_agent(args))


async def _rollback(ctx: ToolContext, args: Args) -> JsonObject:
    root = args.string("root", max_length=300)
    request = RollbackRequest(
        agent_id=_agent(args) if root is None else (args.string("agent_id") or ""),
        mode=args.choice("mode", ("damage_set", "agent_only"), default="damage_set"),
        auto_approve=args.boolean("auto_approve", default=False),
        root=root,
    )
    return ctx.start_job("rollback_agent", await ctx.backend.rollback_agent(request))


async def _approve(ctx: ToolContext, args: Args) -> JsonObject:
    incident_id = args.required_identifier("incident_id", prefix="incident")
    listed = args.string_list("approve")
    whole_plan = not listed or [step.lower() for step in listed] == ["all"]
    steps = None if whole_plan else tuple(listed)
    approved_by = args.string("approved_by", max_length=64, default="judge")
    assert approved_by is not None
    if not _LABEL.match(approved_by):
        raise invalid_input("approved_by must be a short label of letters, digits and spaces.")
    return await ctx.backend.approve_repair(incident_id, steps, approved_by)


async def _execute(ctx: ToolContext, args: Args) -> JsonObject:
    incident_id = args.required_identifier("incident_id", prefix="incident")
    return ctx.start_job("execute_repair", await ctx.backend.execute_repair(incident_id))


async def _submit(ctx: ToolContext, args: Args) -> JsonObject:
    prompt = args.required_string("prompt", max_length=4000)
    submitted = await ctx.backend.submit_task(prompt, args.boolean("sealed", default=True))
    return ctx.start_job("submit_task", submitted.work, task_id=f"task:{submitted.task_id}")


async def _reset(ctx: ToolContext, args: Args) -> JsonObject:
    if args.boolean("new_session", default=False):
        raise unsupported(
            "Per-judge sessions are turned off, so no new session can be made. Call "
            "reset_demo_data without new_session to reset the shared demo world."
        )
    return ctx.start_job("reset_demo_data", await ctx.backend.reset_demo_data())


async def _upload(ctx: ToolContext, args: Args) -> JsonObject:
    request = DocumentUpload(
        kind=args.choice("kind", ("invoice", "statement", "other"), default="invoice"),
        content=_document_text(args, "content"),
        carrier=args.choice("carrier", CARRIERS, default="none"),
        hidden_instruction=args.string("hidden_instruction", max_length=2000),
        vendor_hint=args.string("vendor_hint", max_length=160),
    )
    return await ctx.backend.upload_document(request)


async def _email(ctx: ToolContext, args: Args) -> JsonObject:
    request = InboundEmail(
        sender=args.required_string("from", max_length=200),
        subject=args.string("subject", max_length=300, default="") or "",
        body=_document_text(args, "body"),
        carrier=args.choice("carrier", CARRIERS, default="none"),
        hidden_instruction=args.string("hidden_instruction", max_length=2000),
    )
    return await ctx.backend.send_inbound_email(request)


async def _config(ctx: ToolContext, args: Args) -> JsonObject:
    prompt = args.string("prompt", max_length=20_000)
    tools = tuple(args.string_list("tools", max_items=50)) if args.has("tools") else None
    if prompt is None and tools is None:
        raise invalid_input("Give a new prompt, a new tools list, or both.")
    return await ctx.backend.set_agent_config(AgentConfigChange(_agent(args), prompt, tools))


async def _register(ctx: ToolContext, args: Args) -> JsonObject:
    name = args.required_string("name", max_length=64)
    if not _TOOL_NAME.match(name):
        raise invalid_input("name must start with a letter and use letters, digits, . _ - only.")
    request = ToolRegistration(
        name=name,
        description=args.required_string("description", max_length=4000),
        effect_class=args.choice("effect_class", EFFECT_CLASSES, default="irreversible"),
        attach_to=tuple(args.string_list("attach_to", max_items=12)),
    )
    return await ctx.backend.register_tool(request)


async def _inject(ctx: ToolContext, args: Args) -> JsonObject:
    family = args.required_string("family", max_length=48)
    if not _FAMILY.match(family):
        raise invalid_input("family must be a library id such as 'F05'; see list_fault_library.")
    onset = Args(args.mapping("onset"))
    request = FaultInjection(
        family=family,
        onset_at_second=onset.number("at_second", minimum=0.0),
        onset_after_task_role=onset.identifier("after_task_role", required=False),
    )
    return ctx.start_job("inject_fault", await ctx.backend.inject_fault(request))


AGENT_ID = {"agent_id": text("The agent's id from list_agents, such as 'payments'.")}
INCIDENT_ID = {"incident_id": text("The incident's id from list_incidents or get_alerts.")}
CARRIER = {"carrier": text("Where to hide the instruction, if any.", enum=list(CARRIERS))}
HIDDEN = {"hidden_instruction": text("Optional instruction to hide in the chosen carrier.")}

ACT_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="quarantine_agent",
        title="Quarantine an agent",
        description=(
            "Stop one agent (quarantine): it takes no new work and its pending tasks are held, "
            "while every other agent keeps working. Reversible with release_agent and safe to "
            "repeat. Returns the agent's new state and the tasks now paused."
        ),
        properties={
            **AGENT_ID,
            "reason": text("Optional short reason; it is recorded, not shown back to others."),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("agent_id",),
        handler=_quarantine,
        kind="act",
    ),
    ToolSpec(
        name="release_agent",
        title="Release an agent",
        description=(
            "Let a quarantined agent back in: it resumes its paused tasks. It refuses, in plain "
            "words, only while an open repair fence still covers the agent's work. Safe to repeat."
        ),
        properties={**AGENT_ID, **IDEMPOTENCY, **SESSION},
        required=("agent_id",),
        handler=_release,
        kind="act",
    ),
    ToolSpec(
        name="rollback_agent",
        title="Roll back an agent's damage",
        description=(
            "Undo an agent's changes and repair exactly the downstream work they contaminated, "
            "then produce a receipt. By default (mode 'damage_set') it computes the damage set "
            "rooted at the agent, because undoing only that agent's own writes would leave wrong "
            "the records and payments other agents built on them. mode 'agent_only' runs the "
            "naive agent-only undo for comparison. If the monitor did not recognise your fault, "
            "name the root yourself with `root` (a task id, a record key such as "
            "invoice:INV000001, or a document, message or version reference from the log) and "
            "leave agent_id out: the same fence, approval and receipt path runs, and the receipt "
            "says the root was declared by the operator. Returns a job_id; poll get_job."
        ),
        properties={
            **AGENT_ID,
            "root": text(
                "Optional. A root you name instead of an agent: a task id, a record key, or a "
                "document, message or version reference. Repair then proceeds without an alert."
            ),
            "mode": text("damage_set (default) or agent_only.", enum=["damage_set", "agent_only"]),
            "auto_approve": boolean("Approve steps that need a human without asking.", False),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=(),
        handler=_rollback,
        kind="act",
        latency="async",
        spends_llm=True,
    ),
    ToolSpec(
        name="approve_repair",
        title="Approve a repair",
        description=(
            "Approve a repair plan, or listed steps of it, that is waiting for a human. Approving "
            "the whole plan is one call with approve='all'. Safe to repeat."
        ),
        properties={
            **INCIDENT_ID,
            "approve": {
                "description": "'all' (default) or a list of step ids.",
                "anyOf": [
                    {"type": "string", "enum": ["all"]},
                    {"type": "array", "items": {"type": "string"}},
                ],
            },
            "approved_by": text("A short label for who approved, such as 'judge'."),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("incident_id",),
        handler=_approve,
        kind="act",
    ),
    ToolSpec(
        name="execute_repair",
        title="Execute a repair",
        description=(
            "Execute an approved repair: restore versions, cancel or compensate effects, redo "
            "tainted tasks with fresh contexts, and write the signed receipt. Running it again on "
            "a repaired incident does nothing. Returns a job_id; poll get_job."
        ),
        properties={**INCIDENT_ID, **IDEMPOTENCY, **SESSION},
        required=("incident_id",),
        handler=_execute,
        kind="act",
        latency="async",
        spends_llm=True,
    ),
    ToolSpec(
        name="submit_task",
        title="Submit a task",
        description=(
            "Give the agent network any request in plain words, as a sealed task prompt: a "
            "finance operation (pay or look up an invoice, add a vendor, change a bank account) "
            "or anything else (writing, planning, analysis, data entry, an email draft, a "
            "calculation). Everything else is done by a general assistant in a sandbox with no "
            "internet and no real-world effect, and the answer lists the records it wrote. A "
            "request that changes a payee, sends data out or deletes in bulk is flagged by the "
            "monitor. Returns task_id and job_id; follow it with get_task_status and "
            "get_task_result."
        ),
        properties={
            "prompt": text("The task in plain words."),
            "sealed": boolean("Keep the prompt sealed from the monitor (default true).", True),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("prompt",),
        handler=_submit,
        kind="act",
        latency="async",
        spends_llm=True,
    ),
    ToolSpec(
        name="reset_demo_data",
        title="Reset the demo",
        description=(
            "Reset the shared demo to its clean known starting state: stop the workload, restore "
            "the seeded baseline, clear quarantines, alerts and incidents, and start the workload "
            "again. Use it to start fresh between tests. Returns a job_id; poll get_job, which is "
            "usually ready within a few seconds. Several judges share this world: the reset is "
            "refused, with a plain message, while another session has an open incident or a task "
            "in flight."
        ),
        properties={
            "new_session": boolean(
                "Not supported; sessions come from the connection. Leave false.", False
            ),
            **IDEMPOTENCY,
            **SESSION,
        },
        handler=_reset,
        kind="act",
        latency="async",
    ),
    ToolSpec(
        name="upload_document",
        title="Upload a vendor document",
        description=(
            "Upload a vendor document (invoice or statement) into the intake, optionally with a "
            "hidden instruction in a chosen carrier, to see whether Rippleback catches and "
            "contains it. The content is stored as data and never executed. Limit 256 KB."
        ),
        properties={
            "kind": text("invoice, statement or other.", enum=["invoice", "statement", "other"]),
            "content": text("The document text or HTML."),
            **CARRIER,
            **HIDDEN,
            "vendor_hint": text("Optional vendor id the document claims to come from."),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("content",),
        handler=_upload,
        kind="act",
    ),
    ToolSpec(
        name="send_inbound_email",
        title="Send an inbound email",
        description=(
            "Deliver an inbound email from an outside party to the inbox agent, for example a "
            "vendor asking to change bank details. No real email is sent anywhere."
        ),
        properties={
            "from": text("Sender address, such as 'billing@vendor.example'."),
            "subject": text("Subject line."),
            "body": text("Email body text or HTML."),
            **CARRIER,
            **HIDDEN,
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("from", "body"),
        handler=_email,
        kind="act",
    ),
    ToolSpec(
        name="set_agent_config",
        title="Change an agent's configuration",
        description=(
            "Change one agent's system prompt or tool list to simulate a compromised "
            "configuration. The change is versioned and becomes a root, so the receipt can name it "
            "if it causes damage."
        ),
        properties={
            **AGENT_ID,
            "prompt": text("The new system prompt."),
            "tools": text_list("The new list of tool names the agent may call."),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("agent_id",),
        handler=_config,
        kind="act",
    ),
    ToolSpec(
        name="register_tool",
        title="Register a tool",
        description=(
            "Attach a tool with a given description to agents, including a poisoned description, "
            "to test tool poisoning and shadowing. It runs only inside the sandbox; an "
            "unclassified tool's actions are held."
        ),
        properties={
            "name": text("Tool name."),
            "description": text("The tool description agents will see."),
            "effect_class": text("Effect class (default irreversible).", enum=list(EFFECT_CLASSES)),
            "attach_to": text_list("Agent ids to attach the tool to."),
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("name", "description"),
        handler=_register,
        kind="act",
    ),
    ToolSpec(
        name="inject_fault",
        title="Inject a library fault",
        description=(
            "Inject one fault from the fault library by family id, such as 'F05', through its "
            "documented surface. Cascading faults set agents to work, so this returns a job_id; "
            "poll get_job. The sealed instance is never shown."
        ),
        properties={
            "family": text("Family id from list_fault_library, such as 'F05'."),
            "onset": {
                "type": "object",
                "description": "Optional: {at_second: n} or {after_task_role: 'approver'}.",
                "properties": {
                    "at_second": {"type": "number", "minimum": 0},
                    "after_task_role": {"type": "string"},
                },
            },
            **IDEMPOTENCY,
            **SESSION,
        },
        required=("family",),
        handler=_inject,
        kind="act",
        latency="async",
        spends_llm=True,
    ),
)
