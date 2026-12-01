"""The repair role: who may call the store's repair tools (decision D00-59).

`store.restore`, `store.get_many_as_of` and `store.query_as_of` are the admin surface of a repair
task (contracts/tools.md section 7). They write or read a record as of any version, so an agent
that could call them could rewrite history or read around the fence. The gateway therefore refuses
them with `RB_DENIED`, before the call reaches the store, unless the calling task is a repair task:

- its token `role` claim is `repair` (the repair task `repair.context` starts), or
- it runs in a repair epoch, epoch 1 or above. A repair redoes a task as the original agent with
  the original role, in the repair's epoch, and its as-of reads are those tasks' calls.

Only the control plane (or the repair code in the gateway process) can start a task with that role
or in that epoch: the agent endpoint always starts epoch 0 under the role of the agent's token. So
an agent cannot give itself either.

The store's MCP adapter repeats the check on the role and epoch the gateway forwards in
`_meta.rippleback`, so a call that skipped this hook still fails closed.
"""

from __future__ import annotations

from typing import Final

from .errors import ErrorCode
from .policy import CallView, Decision, ResultView, TaskView

REPAIR_ROLE: Final = "repair"
REPAIR_TOOLS: Final[frozenset[str]] = frozenset(
    {"store.restore", "store.get_many_as_of", "store.query_as_of"}
)


def is_repair_caller(role: str | None, epoch: object) -> bool:
    """A repair task: role `repair`, or any task of a repair epoch (1 and above)."""
    return role == REPAIR_ROLE or (isinstance(epoch, int) and epoch >= 1)


def denial_reason(tool: str, role: str | None) -> str:
    named = f"role {role!r}" if role else "no role"
    return f"{tool} is a repair tool; the caller has {named}, not {REPAIR_ROLE!r}"


class RepairRolePolicy:
    """Refuses a repair tool for a caller that is not a repair task. Allows everything else."""

    async def start(self, task: TaskView) -> Decision:
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        if call.tool in REPAIR_TOOLS and not is_repair_caller(call.role, call.epoch):
            return Decision.deny(denial_reason(call.tool, call.role), code=ErrorCode.DENIED)
        return Decision()

    async def post(self, call: CallView, result: ResultView) -> Decision:
        return Decision()
