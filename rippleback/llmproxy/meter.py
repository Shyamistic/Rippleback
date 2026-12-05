"""Per-agent metering and the global spend cap (W18).

Costs are integers in nano-USD (10^-9 USD) so nothing rounds. The cap is in minor units (cents) as
`RB_GLOBAL_LLM_SPEND_CAP` is everywhere else. A cap of 0 allows no model spend at all.

Before a provider call the proxy reserves the worst-case cost of the call (the estimated prompt plus
the output limit). A call that would take spend plus reservations over the cap is refused, so
concurrent calls cannot overshoot the cap. The reservation is replaced by the real cost, or dropped
if the call failed. The proxy is a single asyncio loop and `reserve` and `settle` do not await, so
no lock is needed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import NANO_PER_MINOR

MAX_TASKS = 5000


@dataclass(slots=True)
class AgentUsage:
    requests: int = 0
    provider_calls: int = 0
    cache_hits: int = 0
    limit_reached: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_nano: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "requests": self.requests,
            "provider_calls": self.provider_calls,
            "cache_hits": self.cache_hits,
            "limit_reached": self.limit_reached,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_nano": self.cost_nano,
        }


@dataclass(slots=True)
class Meter:
    cap_nano: int
    input_nano_per_token: int
    output_nano_per_token: int
    currency: str = "USD"
    spent_nano: int = 0
    reserved_nano: int = 0
    agents: dict[str, AgentUsage] = field(default_factory=dict)
    task_cap_nano: int = 0
    tasks: dict[str, int] = field(default_factory=dict)
    """Spend per task in nano-USD, the newest `MAX_TASKS` tasks (the ops layer sums a session)."""

    def usage(self, agent_id: str) -> AgentUsage:
        return self.agents.setdefault(agent_id, AgentUsage())

    def cost(self, input_tokens: int, output_tokens: int) -> int:
        return input_tokens * self.input_nano_per_token + output_tokens * self.output_nano_per_token

    def reserve(self, input_estimate: int, output_limit: int) -> int | None:
        """Hold the worst-case cost, or return None when the cap does not allow the call."""
        worst = self.cost(input_estimate, output_limit)
        if self.spent_nano + self.reserved_nano + worst > self.cap_nano:
            return None
        self.reserved_nano += worst
        return worst

    def task_over(self, task_id: str, worst: int) -> bool:
        """Whether one more call of at most `worst` would take the task over its own cap."""
        return self.task_cap_nano > 0 and self.tasks.get(task_id, 0) + worst > self.task_cap_nano

    def settle(
        self,
        agent_id: str,
        reserved: int,
        input_tokens: int,
        output_tokens: int,
        task_id: str = "",
    ) -> int:
        """Replace a reservation with the real cost and charge the agent."""
        self.reserved_nano -= reserved
        cost = self.cost(input_tokens, output_tokens)
        self.spent_nano += cost
        usage = self.usage(agent_id)
        usage.provider_calls += 1
        usage.input_tokens += input_tokens
        usage.output_tokens += output_tokens
        usage.cost_nano += cost
        if task_id:
            self.tasks[task_id] = self.tasks.pop(task_id, 0) + cost
            while len(self.tasks) > MAX_TASKS:
                del self.tasks[next(iter(self.tasks))]
        return cost

    def release(self, reserved: int) -> None:
        self.reserved_nano -= reserved

    def snapshot(self) -> dict[str, Any]:
        spent_minor = -(-self.spent_nano // NANO_PER_MINOR)
        return {
            "currency": self.currency,
            "cap_minor": self.cap_nano // NANO_PER_MINOR,
            "spent_minor": spent_minor,
            "spent_nano": self.spent_nano,
            "reserved_nano": self.reserved_nano,
            "agents": {name: use.as_dict() for name, use in sorted(self.agents.items())},
            "task_cap_minor": self.task_cap_nano // NANO_PER_MINOR,
            "tasks": dict(self.tasks),
        }
