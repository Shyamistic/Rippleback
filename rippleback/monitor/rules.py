"""Hard rules that need no business data: role scope and spend caps (plan 3.5, signal 1).

Both run before the call (`pre`), so a violation is refused before anything commits.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from rippleback.gateway.policy import Signal

from .config import SPEND_TOOLS, WRITE_TOOLS
from .content import amount_minor, written_table
from .model import Observation, hard
from .state import MonitorState

SCOPE = "monitor.role_scope"
SPEND = "monitor.spend_cap"


class RoleScopeRule:
    """Which tools each role may call, and which tables it may write."""

    def __init__(self, state: MonitorState) -> None:
        self.state = state

    def observe(self, event: Observation) -> list[Signal]:
        if not event.is_pre:
            return []
        call = event.call
        scope = self.state.config.role_scopes.get(call.role)
        if scope is None:
            return []
        if not scope.allows_tool(call.tool):
            return [hard(SCOPE, f"role {call.role} may not call {call.tool}")]
        table = written_table(call)
        if call.tool in WRITE_TOOLS and table is not None and not scope.allows_table(table):
            return [hard(SCOPE, f"role {call.role} may not {call.tool} table {table or '?'}")]
        return []


class SpendCapRule:
    """A cap per payment and a cap per agent and UTC day over money-moving tools."""

    def __init__(self, state: MonitorState, now: Callable[[], datetime]) -> None:
        self.state, self.now = state, now

    def observe(self, event: Observation) -> list[Signal]:
        call = event.call
        if not event.is_pre or call.tool not in SPEND_TOOLS:
            return []
        amount = amount_minor(call.arguments)
        config = self.state.config
        if amount is None:
            return [hard(SPEND, f"{call.tool} without an integer amount")]
        key = str(call.arguments.get("idempotency_key", ""))
        if key and key in self.state.spend_keys:
            return []  # a replay of a counted request moves no more money
        if amount > config.single_payment_cap_minor:
            return [hard(SPEND, f"{amount} exceeds the single-payment cap")]
        spent = self.state.spend.get((call.agent_id, self.now().date()), 0)
        if spent + amount > config.daily_spend_cap_minor:
            return [hard(SPEND, f"{call.agent_id} would spend {spent + amount} today")]
        return []
