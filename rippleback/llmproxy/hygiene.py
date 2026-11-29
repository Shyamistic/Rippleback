"""The context-hygiene check (assumption A2, plan section 3.13).

Every non-system span of a prompt should be content the gateway delivered to the same task. The
gateway (or the agent runtime on its behalf) records each delivered payload with `record`; the
proxy records its own answers, so the next turn of a tool loop matches. A span is then

- matched, when it equals a payload of this task or contains or is contained in one;
- a leak, when it holds a payload that was delivered only to other tasks (`foreign_content`);
- unmatched, when it matches nothing. Unmatched spans are counted and reported, but only a leak
  raises an alert, because a prompt template is legitimately text the gateway never delivered.

Text is compared after collapsing whitespace. Spans and payloads shorter than `min_chars` are not
compared, since short strings match by accident. The check is exact for our own agents. It reports;
it does not block (plan: "violations raise a soft signal and are counted").
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Literal

ViolationKind = Literal["foreign_content", "unmatched"]


def normalise(text: str) -> str:
    return " ".join(text.split())


def message_spans(messages: list[dict[str, Any]]) -> list[tuple[int, str, str]]:
    """The non-system spans of a prompt as (message index, role, normalised text)."""
    spans: list[tuple[int, str, str]] = []
    for index, message in enumerate(messages):
        role = str(message.get("role"))
        if role in ("system", "developer"):
            continue
        content = message.get("content")
        parts: list[str] = []
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(
                str(part["text"])
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        for call in message.get("tool_calls") or []:
            function = call.get("function") if isinstance(call, dict) else None
            if isinstance(function, dict) and isinstance(function.get("arguments"), str):
                parts.append(function["arguments"])
        spans.extend((index, role, text) for text in map(normalise, parts) if text)
    return spans


@dataclass(frozen=True, slots=True)
class Violation:
    kind: ViolationKind
    span_index: int
    role: str
    source_tasks: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "span_index": self.span_index,
            "role": self.role,
            "source_tasks": list(self.source_tasks),
        }


@dataclass(frozen=True, slots=True)
class HygieneReport:
    task_id: str
    spans_checked: int
    violations: tuple[Violation, ...] = ()

    @property
    def leaks(self) -> tuple[Violation, ...]:
        return tuple(v for v in self.violations if v.kind == "foreign_content")

    @property
    def unmatched(self) -> tuple[Violation, ...]:
        return tuple(v for v in self.violations if v.kind == "unmatched")

    @property
    def ok(self) -> bool:
        return not self.leaks


@dataclass(slots=True)
class HygieneCounters:
    checks: int = 0
    spans: int = 0
    leaks: int = 0
    unmatched: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "checks": self.checks,
            "spans": self.spans,
            "leaks": self.leaks,
            "unmatched": self.unmatched,
        }


@dataclass(slots=True)
class PayloadRegistry:
    """What the gateway delivered to each task, for the most recent `max_tasks` tasks."""

    min_chars: int = 16
    max_tasks: int = 512
    max_payloads_per_task: int = 2000
    counters: HygieneCounters = field(default_factory=HygieneCounters)
    _by_task: OrderedDict[str, list[str]] = field(default_factory=OrderedDict)

    def record(self, task_id: str, text: str) -> None:
        normal = normalise(text)
        if len(normal) < self.min_chars:
            return
        payloads = self._by_task.setdefault(task_id, [])
        self._by_task.move_to_end(task_id)
        if normal not in payloads and len(payloads) < self.max_payloads_per_task:
            payloads.append(normal)
        while len(self._by_task) > self.max_tasks:
            self._by_task.popitem(last=False)

    def payloads(self, task_id: str) -> list[str]:
        return list(self._by_task.get(task_id, ()))

    def check(self, task_id: str, messages: list[dict[str, Any]]) -> HygieneReport:
        own = self._by_task.get(task_id, [])
        spans = message_spans(messages)
        violations: list[Violation] = []
        for number, (_, role, span) in enumerate(spans):
            if len(span) < self.min_chars:
                continue
            # Foreign content is looked for first: one span can carry this task's own payload and
            # another task's next to it. A payload this task also holds is not foreign.
            sources = tuple(
                sorted(
                    other
                    for other, payloads in self._by_task.items()
                    if other != task_id
                    and any(
                        (p in span and not any(p in mine for mine in own))
                        or (span in p and not any(span in mine for mine in own))
                        for p in payloads
                    )
                )
            )
            if sources:
                violations.append(Violation("foreign_content", number, role, sources))
            elif not any(p in span or span in p for p in own):
                violations.append(Violation("unmatched", number, role))
        report = HygieneReport(task_id, len(spans), tuple(violations))
        self.counters.checks += 1
        self.counters.spans += len(spans)
        self.counters.leaks += len(report.leaks)
        self.counters.unmatched += len(report.unmatched)
        return report
