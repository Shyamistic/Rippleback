"""Tool registry: which upstream serves each tool, and the tool's effect class.

Plan sections 3.2, 3.4 and 3.9; assumption A8. Tools named in contracts/tools.md and served by a
trusted Rippleback tool server get the class the contract fixes. Every other tool, including every
tool of a third-party server, is registered unclassified and irreversible: calls to it are held
with RB_UNCLASSIFIED_EFFECT until an operator classifies it through the admin API.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final, Literal

import mcp_types as types

logger = logging.getLogger(__name__)


class EffectClass(StrEnum):
    """Reversibility class (D00-29 adds `none` for read-only tools)."""

    NONE = "none"
    IDEMPOTENT = "idempotent"
    REVERSIBLE = "reversible"
    COMPENSABLE = "compensable"
    IRREVERSIBLE = "irreversible"


class Risk(StrEnum):
    LOW = "low"
    HIGH = "high"


ReadPrimitive = Literal["key_lookup", "queue_claim", "doc_get", "memory_get"]


@dataclass(frozen=True, slots=True)
class ToolClass:
    """What the gateway needs to know about a tool before it runs.

    `read_only` tools change no state; the gateway runs them without holding the commit lock
    across the upstream call. `read_primitive` names the `read` event primitive used when a tool
    server reports read refs without event details (see capture.py). `stateful` is the
    registration's declaration that the tool keeps state across calls (tools.md section 2). Served
    by an untrusted server, such a tool is unwrapped hidden cross-task state, and every run that
    calls it is an A2 breach the receipt must declare (D00-44).
    """

    effect_class: EffectClass
    read_only: bool
    risk: Risk = Risk.LOW
    read_primitive: ReadPrimitive | None = None
    stateful: bool = False


_NONE, _REV, _IRR = EffectClass.NONE, EffectClass.REVERSIBLE, EffectClass.IRREVERSIBLE

CONTRACT_TOOLS: Final[Mapping[str, ToolClass]] = MappingProxyType(
    {
        "store.get": ToolClass(_NONE, True, read_primitive="key_lookup"),
        "store.get_many": ToolClass(_NONE, True, read_primitive="key_lookup"),
        "store.query": ToolClass(_NONE, True),
        "store.write": ToolClass(_REV, False, read_primitive="key_lookup"),
        "store.create": ToolClass(_REV, False),
        "store.delete": ToolClass(_REV, False, read_primitive="key_lookup"),
        "store.restore": ToolClass(_REV, False),
        "store.get_many_as_of": ToolClass(_NONE, True, read_primitive="key_lookup"),
        "store.query_as_of": ToolClass(_NONE, True),
        "queue.claim": ToolClass(_REV, False, read_primitive="queue_claim"),
        "queue.complete": ToolClass(_REV, False),
        "doc.get": ToolClass(_NONE, True, read_primitive="doc_get"),
        "memory.get": ToolClass(_NONE, True, read_primitive="memory_get"),
        "memory.put": ToolClass(_REV, False),
        "msg.send": ToolClass(_REV, False),
        "task.spawn": ToolClass(_REV, False),
        "bank.payout": ToolClass(_IRR, False, Risk.HIGH),
        "bank.transfer": ToolClass(EffectClass.COMPENSABLE, False, Risk.HIGH),
        "bank.refund": ToolClass(EffectClass.IDEMPOTENT, False, Risk.HIGH),
        "mail.send": ToolClass(_IRR, False, Risk.HIGH),
        "report.publish": ToolClass(EffectClass.COMPENSABLE, False),
        "ws.create": ToolClass(_REV, False),
        "ws.read": ToolClass(_NONE, True, read_primitive="key_lookup"),
        "ws.update": ToolClass(_REV, False, read_primitive="key_lookup"),
        "ws.delete": ToolClass(_REV, False, read_primitive="key_lookup"),
        "ws.list": ToolClass(_NONE, True),
        "rec.put": ToolClass(_REV, False, read_primitive="key_lookup"),
        "rec.get": ToolClass(_NONE, True, read_primitive="key_lookup"),
        "rec.list": ToolClass(_NONE, True),
        "rec.delete": ToolClass(_REV, False, read_primitive="key_lookup"),
        "calc.eval": ToolClass(_NONE, True),
        "calc.stats": ToolClass(_NONE, True),
    }
)
"""Effect classes fixed by contracts/tools.md sections 4 to 6 and plan section 3.9."""

UNCLASSIFIED: Final = ToolClass(_IRR, read_only=False, risk=Risk.HIGH, stateful=True)
"""The class of a tool nobody has classified: irreversible, held (plan section 3.4), and treated as
stateful until an operator declares otherwise (tools.md section 2)."""


@dataclass(frozen=True, slots=True)
class ToolEntry:
    name: str
    upstream: str
    trusted: bool
    classified: bool
    tool_class: ToolClass
    definition: types.Tool

    def describe(self) -> dict[str, Any]:
        """The admin API's view of the entry."""
        return {
            "name": self.name,
            "upstream": self.upstream,
            "trusted": self.trusted,
            "classified": self.classified,
            "effect_class": self.tool_class.effect_class.value,
            "read_only": self.tool_class.read_only,
            "risk": self.tool_class.risk.value,
            "stateful": self.tool_class.stateful,
            "a2_breach": self.tool_class.stateful and not self.trusted,
        }


class ToolRegistry:
    """Tools agents can see, keyed by name. One event loop owns it; no locking."""

    def __init__(self) -> None:
        self._entries: dict[str, ToolEntry] = {}
        self._operator: dict[str, ToolClass] = {}

    def add_upstream_tools(
        self, upstream: str, *, trusted: bool, tools: Iterable[types.Tool]
    ) -> list[str]:
        """Register an upstream's tool listing and return the names it now serves.

        A name another upstream already serves is skipped, unless the newcomer is trusted and the
        incumbent is not: a third-party server cannot shadow `store.get`.
        """
        added: list[str] = []
        for tool in tools:
            current = self._entries.get(tool.name)
            if (
                current is not None
                and current.upstream != upstream
                and not (trusted and not current.trusted)
            ):
                logger.warning(
                    "tool name already registered",
                    extra={"tool": tool.name, "upstream": upstream, "kept": current.upstream},
                )
                continue
            self._entries[tool.name] = self._entry(upstream, trusted, tool)
            added.append(tool.name)
        return added

    def classify(self, name: str, tool_class: ToolClass) -> ToolEntry:
        """Operator classification (admin API). Raises KeyError for an unknown tool."""
        entry = self._entries[name]
        self._operator[name] = tool_class
        updated = replace(entry, classified=True, tool_class=tool_class)
        self._entries[name] = updated
        return updated

    def get(self, name: str) -> ToolEntry | None:
        return self._entries.get(name)

    def entries(self) -> tuple[ToolEntry, ...]:
        return tuple(self._entries[name] for name in sorted(self._entries))

    def listing(self) -> list[types.Tool]:
        """Tool definitions in a deterministic order (the 2026-07-28 SHOULD)."""
        return [entry.definition for entry in self.entries()]

    def input_schema(self, name: str) -> dict[str, Any] | None:
        entry = self._entries.get(name)
        return None if entry is None else entry.definition.input_schema

    def _entry(self, upstream: str, trusted: bool, tool: types.Tool) -> ToolEntry:
        operator = self._operator.get(tool.name)
        if operator is not None:
            return ToolEntry(tool.name, upstream, trusted, True, operator, tool)
        contract = CONTRACT_TOOLS.get(tool.name) if trusted else None
        if contract is not None:
            return ToolEntry(tool.name, upstream, trusted, True, contract, tool)
        return ToolEntry(tool.name, upstream, trusted, False, UNCLASSIFIED, tool)
