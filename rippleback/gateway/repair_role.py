"""The repair role: who may call the store's repair tools (decision D00-59).

`store.restore`, `store.get_many_as_of` and `store.query_as_of` are the admin surface of a repair
task (contracts/tools.md section 7). They write or read a record as of any version, so an agent
that could call them could rewrite history or read around the fence. The gateway therefore refuses
them for every task whose token `role` claim is not `repair`, with `RB_DENIED`, before the call
reaches the store. The repair path starts its task with that role (`repair.context`), and the
control plane alone issues tokens, so an agent cannot choose it.

The store's MCP adapter repeats the check on the role the gateway forwards in
`_meta.rippleback.role`, so a call that skipped this hook still fails closed.
"""

from __future__ import annotations

from typing import Final

from .errors import ErrorCode
from .policy import CallView, Decision, ResultView, TaskView

REPAIR_ROLE: Final = "repair"
REPAIR_TOOLS: Final[frozenset[str]] = frozenset(
    {"store.restore", "store.get_many_as_of", "store.query_as_of"}
)


def denial_reason(tool: str, role: str | None) -> str:
    named = f"role {role!r}" if role else "no role"
    return f"{tool} is a repair tool; the caller has {named}, not {REPAIR_ROLE!r}"


class RepairRolePolicy:
    """Refuses a repair tool for a caller without the repair role. Allows everything else."""

    async def start(self, task: TaskView) -> Decision:
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        if call.tool in REPAIR_TOOLS and call.role != REPAIR_ROLE:
            return Decision.deny(denial_reason(call.tool, call.role), code=ErrorCode.DENIED)
        return Decision()

    async def post(self, call: CallView, result: ResultView) -> Decision:
        return Decision()
