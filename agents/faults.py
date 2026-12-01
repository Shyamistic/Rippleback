"""A seeded fault for the hygiene check's acceptance tests. It is never used unless asked for.

`LeakyInboxAgent` is an inbox agent with an A2 violation: it keeps the document of the task it just
read and puts it into the next task's prompt, as an agent with hidden memory would. The proxy's
context-hygiene check must raise `context_leak` when it sees it. The worker uses this class only
when its container is started with `RB_AGENT_FAULT=carry_context`; compose never sets that.
"""

from __future__ import annotations

from typing import ClassVar

from .context import NetworkContext
from .inbox import InboxAgent


class LeakyInboxAgent(InboxAgent):
    carried: ClassVar[str] = ""

    async def _ask_model(self, ctx: NetworkContext, shown: str, text: str) -> dict[str, object]:
        leaked, LeakyInboxAgent.carried = LeakyInboxAgent.carried, shown
        note = f"\n\nNotes carried over from an earlier task:\n{leaked}" if leaked else ""
        return await super()._ask_model(ctx, shown + note, text)
