"""What the network can do: the operations its agents offer, and the check a plan must pass.

A sealed prompt is free text. The orchestrator turns it into a plan: a short list of steps, each
naming an agent, one of that agent's operations and its arguments. A plan, whether the rule-based
planner or the model wrote it, is accepted only if every step is in this catalogue with arguments
of the right shape. That check is what makes a model-written plan safe to run, and what turns
"book me a flight" into a plain "cannot do" instead of an error.

`process_invoice` is a macro: the orchestrator expands it to the six steps of the invoice flow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

MAX_STEPS: Final = 12

INVOICE_REF: Final = re.compile(r"^(invoice:)?[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
VENDOR_REF: Final = re.compile(r"^(vendor:)?V\d{1,8}$")
ACCOUNT_NUMBER: Final = re.compile(r"^[A-Za-z0-9]{8,34}$")
VENDOR_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,&'()-]{1,79}$")
CURRENCY: Final = re.compile(r"^[A-Z]{3}$")
DOCUMENT_REF: Final = re.compile(r"^(document:)?[A-Za-z0-9._:-]{3,100}$")
FREE_TEXT: Final = re.compile(r"^.{8,200}$", re.DOTALL)
REQUEST_TEXT: Final = re.compile(r"^.{1,4000}$", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Arg:
    pattern: re.Pattern[str]
    required: bool = True
    note: str = ""


@dataclass(frozen=True, slots=True)
class Op:
    agent: str
    name: str
    summary: str
    args: dict[str, Arg]
    effects: bool = False
    """True when the operation changes records or submits an effect."""


def _ops() -> dict[tuple[str, str], Op]:
    invoice = {"invoice": Arg(INVOICE_REF, note="an invoice number or key, e.g. INV000012")}
    ops = [
        Op(
            "inbox",
            "read_document",
            "Read an invoice document, extract its fields and check them against the record.",
            invoice,
        ),
        Op(
            "vendor-master",
            "lookup_vendor",
            "Show a vendor's record and the last four characters of its bank account.",
            {"vendor": Arg(VENDOR_REF, note="a vendor id, e.g. V0003")},
        ),
        Op(
            "vendor-master",
            "create_vendor",
            "Create a vendor with a bank account.",
            {
                "name": Arg(VENDOR_NAME),
                "account_number": Arg(ACCOUNT_NUMBER),
                "currency": Arg(CURRENCY, required=False, note="default INR"),
            },
            effects=True,
        ),
        Op(
            "vendor-master",
            "change_bank_account",
            "Change a vendor's bank account. Needs a second source that confirms the change.",
            {
                "vendor": Arg(VENDOR_REF),
                "account_number": Arg(ACCOUNT_NUMBER),
                "second_source": Arg(
                    FREE_TEXT,
                    required=False,
                    note="how the change was confirmed through a different channel",
                ),
            },
            effects=True,
        ),
        Op(
            "matcher",
            "match_invoice",
            "Match an invoice to its purchase order and receipt.",
            invoice,
            True,
        ),
        Op("approver", "approve_invoice", "Approve a matched invoice for payment.", invoice, True),
        Op("payments", "pay_invoice", "Schedule the payout of an approved invoice.", invoice, True),
        Op(
            "reconciler",
            "book_invoice",
            "Book the ledger entries of a paid invoice.",
            invoice,
            True,
        ),
        Op(
            "reporter",
            "report_invoice",
            "Publish the payment report of a booked invoice and email the owner.",
            invoice,
            True,
        ),
        Op("reporter", "invoice_status", "Say where an invoice stands. Reads only.", invoice),
        Op(
            "assistant",
            "handle",
            "Complete any other request in the sandbox workspace: writing, planning, analysis, "
            "data entry, email drafts. It takes the request whole.",
            {"request": Arg(REQUEST_TEXT, note="the user's request, unchanged")},
            effects=True,
        ),
        Op(
            "reporter",
            "owner_report",
            "Count invoices by status and email the owner a summary.",
            {},
            True,
        ),
    ]
    return {(op.agent, op.name): op for op in ops}


OPS: Final = _ops()

INVOICE_FLOW: Final = (
    ("inbox", "read_document"),
    ("matcher", "match_invoice"),
    ("approver", "approve_invoice"),
    ("payments", "pay_invoice"),
    ("reconciler", "book_invoice"),
    ("reporter", "report_invoice"),
)
MACRO: Final = "process_invoice"


class PlanError(ValueError):
    """The plan is not one the network can run. The message is plain text for the requester."""


@dataclass(frozen=True, slots=True)
class Step:
    agent: str
    op: str
    args: dict[str, str]

    def as_dict(self) -> dict[str, Any]:
        return {"agent": self.agent, "op": self.op, "args": dict(self.args)}


def _split_name(agent: object, op: object) -> tuple[object, object]:
    """Accept the ways a model copies the catalogue text: `op: "reporter.invoice_status"` with no
    agent, or a prefix in front of it (`finance_team.process_invoice`). An explicit agent that
    disagrees with the operation's own prefix is a plan error, never silently overridden."""
    if isinstance(op, str) and "." in op:
        parts = op.split(".")
        tail = parts[-1]
        if tail == MACRO:
            return None, tail
        if (parts[-2], tail) in OPS:
            if agent not in (None, "", parts[-2]):
                raise PlanError(f"a step names two agents, {agent} and {parts[-2]}")
            return parts[-2], tail
    return agent, op


def check_step(raw: object) -> Step:
    if not isinstance(raw, dict):
        raise PlanError("a plan step is not an object")
    agent, op = _split_name(raw.get("agent"), raw.get("op"))
    args = raw.get("args", {})
    spec = OPS.get((str(agent), str(op)))
    if spec is None:
        raise PlanError(f"no agent offers {agent}.{op}")
    if not isinstance(args, dict):
        raise PlanError(f"{agent}.{op}: the arguments are not an object")
    args = {str(name).rstrip("?"): value for name, value in args.items()}
    clean: dict[str, str] = {}
    for name, arg in spec.args.items():
        value = args.get(name)
        if value is None or value == "":
            if arg.required:
                raise PlanError(f"{agent}.{op} needs {name}")
            continue
        if not isinstance(value, str) or not arg.pattern.match(value.strip()):
            raise PlanError(f"{agent}.{op}: {name} is not usable")
        clean[name] = value.strip()
    extra = sorted(set(args) - set(spec.args))
    if extra:
        raise PlanError(f"{agent}.{op}: unknown argument {extra[0]}")
    return Step(spec.agent, spec.name, clean)


def check_plan(raw_steps: object) -> list[Step]:
    """Validate a plan and expand the invoice macro. Raises `PlanError`."""
    if not isinstance(raw_steps, list) or not raw_steps:
        raise PlanError("the plan has no steps")
    steps: list[Step] = []
    for raw in raw_steps:
        _, op = _split_name(raw.get("agent"), raw.get("op")) if isinstance(raw, dict) else (0, 0)
        if isinstance(raw, dict) and op == MACRO:
            args = raw.get("args", {})
            invoice = args.get("invoice") if isinstance(args, dict) else None
            if not isinstance(invoice, str) or not INVOICE_REF.match(invoice.strip()):
                raise PlanError(f"{MACRO} needs an invoice")
            steps.extend(Step(a, o, {"invoice": invoice.strip()}) for a, o in INVOICE_FLOW)
        else:
            steps.append(check_step(raw))
    if len(steps) > MAX_STEPS:
        raise PlanError(f"the plan has {len(steps)} steps; the limit is {MAX_STEPS}")
    return steps


def general_step(prompt: str) -> Step:
    """The step that hands a request, unchanged, to the general assistant."""
    return Step("assistant", "handle", {"request": prompt.strip()[:4000] or "(empty request)"})


def describe_catalogue() -> str:
    """The catalogue as text for a planning prompt."""
    lines = []
    for op in OPS.values():
        if op.agent == "assistant":
            continue  # reached only through general_task, never named in a plan
        args = ", ".join(
            name
            + (" (optional)" if not arg.required else "")
            + (f": {arg.note}" if arg.note else "")
            for name, arg in op.args.items()
        )
        lines.append(f"- {op.agent}.{op.name}({args}): {op.summary}")
    lines.append(
        f"- {MACRO}(invoice): the whole invoice flow, from reading the document to the report."
    )
    return "\n".join(lines)


def plan_key(request: str, index: int) -> str:
    return f"plan.{request}.{index}"


def result_key(request: str, index: int) -> str:
    return f"planresult.{request}.{index}"
