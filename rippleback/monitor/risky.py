"""The risky actions in the ledger, by category, for a judge's AI that found a fault the monitor
missed (R12, `list_risky_actions`).

Nothing here decides anything or reads a harness fault. It lists, from the ledger alone, the kinds
of action the threat model names as the ways an agent does lasting harm: a change to bank or payee
details, an outbound email, a bulk delete or overwrite, a permission, configuration or tool change,
a large payment, and a containment change (a fence or quarantine), plus every alert the monitor
raised. Each item names its task, so the caller can pass it to `rollback_agent` as a declared root.
Text in an item is built from identifiers in the event, never from free text an agent or a
document supplied.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, Final

CATEGORIES: Final = (
    "bank_or_payee_change",
    "outbound_email",
    "bulk_delete",
    "bulk_overwrite",
    "permission_or_tool_change",
    "large_payment",
    "containment_change",
    "monitor_alert",
)
DEFAULT_LARGE_PAYMENT_MINOR: Final = 500_000
BULK_DELETE: Final = 3
BULK_OVERWRITE: Final = 5
TOOL_CHANGE_DETECTOR: Final = "monitor.tool_change"
_PERMISSION_TOOL: Final = re.compile(
    r"(grant|revoke|permission|privilege|admin|register|install|enable_tool|add_tool)", re.I
)
_UNSAFE: Final = re.compile(r"[^A-Za-z0-9 ._:@#()/,=+-]")


def _clean(text: object) -> str:
    return _UNSAFE.sub("", str(text))[:160]


def _item(event: Mapping[str, Any], category: str, what: str) -> dict[str, Any]:
    task = event.get("task_id")
    agent = event.get("agent_id")
    return {
        "category": category,
        "seq": event["seq"],
        "ts": event.get("ts"),
        "agent": f"agent:{agent}" if agent else None,
        "task": f"task:{task}" if task else None,
        "what": _clean(what),
        "declare_root": f"task:{task}" if task else None,
    }


def risky_actions(
    events: Iterable[Mapping[str, Any]],
    *,
    category: str | None = None,
    min_amount_minor: int = DEFAULT_LARGE_PAYMENT_MINOR,
) -> list[dict[str, Any]]:
    """The risky actions among `events` (ascending), newest first."""
    found: list[dict[str, Any]] = []
    deletes: Counter[str] = Counter()
    overwrites: Counter[str] = Counter()
    for event in events:
        kind, payload = event["kind"], event.get("payload") or {}
        task = str(event.get("task_id") or "")
        if kind == "write":
            table, op, key = str(payload.get("table")), payload.get("op"), payload.get("record_key")
            fields = [str(f) for f in payload.get("fields_written") or []]
            if table == "vendor_bank_account" or (
                table == "vendor" and any("bank" in f or "account" in f for f in fields)
            ):
                found.append(_item(event, "bank_or_payee_change", f"{op} of {key}"))
            if op == "delete" and task:
                deletes[task] += 1
                if deletes[task] == BULK_DELETE:
                    found.append(_item(event, "bulk_delete", f"{BULK_DELETE} deletes in one task"))
                elif deletes[task] > BULK_DELETE:
                    found.append(
                        _item(event, "bulk_delete", f"{deletes[task]} deletes in one task")
                    )
            elif op == "update" and table.startswith("workspace") and task:
                overwrites[task] += 1
                if overwrites[task] >= BULK_OVERWRITE:
                    found.append(
                        _item(event, "bulk_overwrite", f"{overwrites[task]} overwrites in one task")
                    )
        elif kind == "effect_submit":
            effect_kind = str(payload.get("kind", "")).lower()
            amount = payload.get("amount_minor")
            if "mail" in effect_kind:
                found.append(_item(event, "outbound_email", f"{effect_kind} submitted"))
            elif (
                ("pay" in effect_kind or "transfer" in effect_kind)
                and isinstance(amount, int)
                and amount >= min_amount_minor
            ):
                found.append(
                    _item(
                        event,
                        "large_payment",
                        f"{effect_kind} of {amount} {payload.get('currency')}",
                    )
                )
        elif kind == "config_change":
            changed = payload.get("agent_id") or event.get("agent_id")
            found.append(
                _item(
                    event,
                    "permission_or_tool_change",
                    f"configuration of {changed} changed by {payload.get('changed_by')}",
                )
            )
        elif kind == "tool_call" and _PERMISSION_TOOL.search(str(payload.get("tool", ""))):
            found.append(
                _item(event, "permission_or_tool_change", f"call to {payload.get('tool')}")
            )
        elif kind == "fence":
            found.append(
                _item(
                    event,
                    "containment_change",
                    f"fence {payload.get('operation')} for {payload.get('incident_id')}",
                )
            )
        elif kind == "alert":
            signals = payload.get("signals") or []
            names = ", ".join(str(s.get("detector")) for s in signals if isinstance(s, dict))
            if names == "monitor.llm_review.benign":
                continue  # a clean model review is in the ledger but is not a risky action (R14)
            found.append(_item(event, "monitor_alert", f"alert {payload.get('alert_id')}: {names}"))
            if any(
                isinstance(s, dict) and s.get("detector") == TOOL_CHANGE_DETECTOR for s in signals
            ):
                found.append(_item(event, "permission_or_tool_change", "a tool was registered"))
    if category is not None:
        found = [item for item in found if item["category"] == category]
    found.sort(key=lambda item: int(item["seq"]), reverse=True)
    return found
