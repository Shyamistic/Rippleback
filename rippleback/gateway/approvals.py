"""Operator approvals as ledger events (contracts revision 2, decision D00-49).

An `approval` event records an operator's decision on a repair plan, or on one open item's proposed
action, bound to the `damage_set_hash` of the plan it covers. It is appended before any step it
gates runs, and its `ts`, `seq` and `hash` are the approval time the console and the receipt report
(console_api.md, `POST /approve`). Approving the same thing twice returns the first event and
appends nothing; a grown damage set has a new hash and so needs a new approval.

The repair planner (W08) decides what needs approval and supplies the plan's hash; the gateway owns
the append. Records are kept in memory, like the rest of the gateway's admin state.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import events
from .events import ApprovalDecision, ApprovalScope, PendingEvent

if TYPE_CHECKING:
    from .core import GatewayCore


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    approval_id: str
    incident_id: str
    decision: ApprovalDecision
    scope: ApprovalScope
    target: str | None
    approved_by: str
    damage_set_hash: str
    ts: str
    seq: int
    hash: str


class Approvals:
    def __init__(self, core: GatewayCore) -> None:
        self._core = core
        self._records: dict[tuple[str, str, str, str | None, str], ApprovalRecord] = {}

    async def record(
        self,
        incident_id: str,
        *,
        approved_by: str,
        damage_set_hash: str,
        decision: ApprovalDecision = "granted",
        scope: ApprovalScope = "plan",
        target: str | None = None,
    ) -> tuple[ApprovalRecord, bool]:
        """Append the approval event, or return the earlier one. True when it was appended."""
        if (scope == "open_item") != (target is not None):
            raise ValueError("an open_item approval names its target; a plan approval does not")
        key = (incident_id, damage_set_hash, scope, target, decision)
        async with self._core.commit_lock:
            existing = self._records.get(key)
            if existing is not None:
                return existing, False
            approval_id = self._core.mint("apv")
            payload = events.approval(
                approval_id=approval_id,
                incident_id=incident_id,
                decision=decision,
                scope=scope,
                target=target,
                approved_by=approved_by,
                damage_set_hash=damage_set_hash,
            )
            ts = self._core.now_ts()
            [ref] = await self._core.append_locked([PendingEvent("approval", payload)], ts)
            record = ApprovalRecord(
                approval_id,
                incident_id,
                decision,
                scope,
                target,
                approved_by,
                damage_set_hash,
                ts,
                ref.seq,
                ref.hash,
            )
            self._records[key] = record
            return record, True

    def for_incident(self, incident_id: str) -> list[ApprovalRecord]:
        return sorted(
            (r for r in self._records.values() if r.incident_id == incident_id),
            key=lambda r: r.seq,
        )
