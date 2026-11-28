"""Incident actions on the control API.

Approval is the gateway's to record (decision D00-49): `POST .../incidents/{id}/approve` appends
the `approval` event and answers like `POST /approve` in console_api.md. Rollback and execute run
the repair planner, which is W08; until it lands they answer 501 and name the owner.

Until W08 can look up the current plan of an incident, the caller passes the plan's
`damage_set_hash`; without it there is no plan to bind the approval to and the answer is 409.
"""

from __future__ import annotations

import re
from typing import Any, Final

from .capture import OBJ_REF
from .core import GatewayCore
from .net import BadRequest
from .tasks import SHA256
from .tokens import IDENTIFIER

Outcome = tuple[int, dict[str, Any]]
MAX_LABEL: Final = 128
_LABEL: Final = re.compile(r"^[^\x00-\x1f]{1,128}$")


def _fail(status: int, error: str, message: str) -> Outcome:
    return status, {"error": error, "message": message}


async def approve(core: GatewayCore, incident_id: str, body: dict[str, Any]) -> Outcome:
    if not IDENTIFIER.match(incident_id):
        raise BadRequest("incident_id must match [A-Za-z0-9._-]{1,128}")
    approved_by = body.get("approved_by")
    if not isinstance(approved_by, str) or not _LABEL.match(approved_by) or not approved_by.strip():
        raise BadRequest("approved_by must be an operator label of 1 to 128 characters")
    damage_set_hash = body.get("damage_set_hash")
    if damage_set_hash is None:
        message = (
            "no repair plan is known for this incident yet; pass the plan's damage_set_hash "
            "(W08's planner will look it up)"
        )
        return _fail(409, "no_plan", message)
    if not isinstance(damage_set_hash, str) or not SHA256.match(damage_set_hash):
        raise BadRequest("damage_set_hash must be a lowercase hex SHA-256")
    decision, scope, target = (
        body.get("decision", "granted"),
        body.get("scope", "plan"),
        body.get("target"),
    )
    if decision not in ("granted", "refused") or scope not in ("plan", "open_item"):
        raise BadRequest("decision is granted or refused; scope is plan or open_item")
    if (scope == "open_item") != (target is not None):
        raise BadRequest("an open_item approval names its target; a plan approval does not")
    if target is not None and (not isinstance(target, str) or not OBJ_REF.match(target)):
        raise BadRequest("target must be an object reference such as effect:e_55")
    record, created = await core.approvals.record(
        incident_id,
        approved_by=approved_by,
        damage_set_hash=damage_set_hash,
        decision=decision,
        scope=scope,
        target=target,
    )
    head = core.ledger.head
    return (201 if created else 200), {
        "incident_id": incident_id,
        "status": "approved" if record.decision == "granted" else "refused",
        "approval_id": record.approval_id,
        "approved_by": record.approved_by,
        "approved_at": record.ts,
        "scope": record.scope,
        "target": record.target,
        "damage_set_hash": record.damage_set_hash,
        "approval_event": {"seq": record.seq, "hash": record.hash},
        "ledger_head": {"seq": head.seq, "hash": head.hash} if head else None,
    }
