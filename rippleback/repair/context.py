"""The repair context: the write side of a repair (strategy.md `RepairContext`).

One `RepairContext` belongs to one incident in one repair epoch. It runs inside the gateway: its
writes are tool calls of a repair task (`store.restore`), its effect steps go through the outbox,
and each step it performs becomes a `repair_step` event of the epoch (strategy.md rule 2). A step
already logged `done` for the incident is not performed again, so running a plan twice is a no-op
(rule 3); approval-gated steps wait for a granted `approval` event for the plan's damage set hash
(rule 8, D00-49).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from rippleback.closure import DamageSet, InMemoryLedgerView
from rippleback.effects.outbox import EffectConflictError, EffectRecord
from rippleback.gateway.events import PendingEvent
from rippleback.gateway.tokens import AgentIdentity

from .model import (
    ApprovalInfo,
    Incident,
    RedoOutcome,
    RepairError,
    StepPlan,
    compensation_key,
    task_id_of,
)
from .runtime import PROTOCOL, Reply
from .sim import World

REPAIR_AGENT = "rb-repair"


def parse_detail(detail: str) -> dict[str, str]:
    """`record=K; tainted=a,b` as a mapping (the planner's record-step detail)."""
    return {
        name: value
        for name, value in (part.strip().split("=", 1) for part in detail.split(";") if "=" in part)
    }


@dataclass(slots=True)
class RestoreRecord:
    """What a record step did, for the receipt."""

    record_key: str
    mode: str  # restore | tombstone
    tainted: tuple[str, ...]
    source: str | None
    result_version: str | None
    seq: int


@dataclass(slots=True)
class EffectRepair:
    """What an effect step did, for the receipt."""

    ref: str
    action: str  # cancelled | compensated | open_item
    mode: str
    seq: int
    compensation_ref: str | None = None


@dataclass(slots=True)
class OpenItem:
    ref: str
    why: str
    proposed_action: str
    approval: str
    amount_minor: int | None = None


@dataclass(slots=True)
class RepairContext:
    """The write side of one repair epoch."""

    world: World
    incident: Incident
    epoch: int
    damage: DamageSet
    damage_set_hash: str
    identity: AgentIdentity | None = None
    task_id: str | None = None
    restores: list[RestoreRecord] = field(default_factory=list)
    effect_repairs: dict[str, EffectRepair] = field(default_factory=dict)
    open_items: dict[str, OpenItem] = field(default_factory=dict)
    cancelled_tasks: dict[str, int] = field(default_factory=dict)
    steps: list[tuple[str, str, str, int]] = field(
        default_factory=list
    )  # kind, target, result, seq
    redo_writes: dict[str, list[tuple[float, str]]] = field(default_factory=dict)
    redone: dict[str, Any] = field(default_factory=dict)
    outcomes: list[RedoOutcome] = field(default_factory=list)
    _view_cache: InMemoryLedgerView | None = None
    r5_rounds: int = 0
    extension_roots: dict[str, int] = field(default_factory=dict)  # root -> seq of its extend step

    # ----- lifecycle -------------------------------------------------------------------------
    async def open(self) -> None:
        """Start the repair task whose tool calls carry the repair's writes."""
        grant = await self.world.core.start_task(REPAIR_AGENT, "repair", epoch=self.epoch)
        assert grant is not None
        self.task_id = grant.task_id
        self.identity = self.world.core.tokens.verify(grant.token, declared_agent=REPAIR_AGENT)

    async def close(self) -> None:
        if self.identity is not None:
            await self.world.core.end_task(self.identity, "ok")
            self.identity = None

    # ----- the log ---------------------------------------------------------------------------
    @property
    def approvals(self) -> list[ApprovalInfo]:
        return [
            ApprovalInfo(
                a.approval_id,
                a.decision,
                a.scope,
                a.target,
                a.approved_by,
                a.damage_set_hash,
                a.seq,
            )
            for a in self.world.core.approvals.for_incident(self.incident.incident_id)
        ]

    def approved_by(self, step: StepPlan) -> str | None:
        """The operator who approved the step for the current damage set, if anyone did."""
        for a in self.approvals:
            if a.decision != "granted" or a.damage_set_hash != self.damage_set_hash:
                continue
            if a.scope == "plan" or (a.scope == "open_item" and a.target == step.target):
                return a.approved_by
        return None

    def logged_steps(self) -> dict[tuple[str, str], str]:
        """(step, target) to result of this incident's `repair_step` events of this epoch."""
        out: dict[tuple[str, str], str] = {}
        for event in self.world.ledger.events():
            payload: Mapping[str, Any] = event["payload"]  # type: ignore[assignment]
            if (
                event["kind"] == "repair_step"
                and event.get("epoch", 0) == self.epoch
                and payload["incident_id"] == self.incident.incident_id
            ):
                out[(payload["step"], payload["target"])] = payload["result"]
        return out

    async def log_step(
        self,
        step: str,
        target: str,
        result: str,
        detail: str = "",
        *,
        approved_by: str | None = None,
        **extra: object,
    ) -> int:
        """Append one `repair_step` event of this epoch and return its seq."""
        payload: dict[str, Any] = {
            "incident_id": self.incident.incident_id,
            "step": step,
            "target": target,
            "result": result,
            "detail": detail,
            "approved_by": approved_by,
            **extra,
        }
        async with self.world.core.commit_lock:
            [ref] = await self.world.core.append_locked(
                [PendingEvent("repair_step", payload, epoch=self.epoch)]
            )
        self.steps.append((step, target, result, ref.seq))
        return int(ref.seq)

    async def call(self, tool: str, **arguments: object) -> Reply:
        """A tool call of the repair task through the gateway."""
        assert self.identity is not None, "open() the context first"
        result = await self.world.core.call_tool(
            self.identity, tool, arguments, protocol_version=PROTOCOL
        )
        return Reply.of(result)

    def view(self) -> InMemoryLedgerView:
        """The closure view of this epoch (events of lower epochs only)."""
        if self._view_cache is None:
            self._view_cache = self.world.view(below_epoch=self.epoch)
        return self._view_cache

    def pending_approval(self, step: StepPlan) -> None:
        """A gated step the operator has not approved: it is an open item, awaiting approval."""
        self.open_items.setdefault(
            step.target,
            OpenItem(
                step.target,
                f"{step.kind} needs operator approval"
                + (f" ({step.amount_minor} minor units)" if step.amount_minor else ""),
                f"approve the {step.kind.replace('_', ' ')} for the current damage set",
                "pending",
                step.amount_minor,
            ),
        )

    # ----- records ---------------------------------------------------------------------------
    async def restore_record(self, step: StepPlan, *, tombstone: bool) -> None:
        """Put the record back to its latest untainted version, or tombstone it (strategy.md)."""
        facts = parse_detail(step.detail)
        key, tainted = facts["record"], tuple(facts["tainted"].split(","))
        target = tainted[0]
        live = self.world.store.live_version(key)
        if live is None or live not in self.damage:
            seq = await self.log_step(
                "tombstone" if tombstone else "restore",
                target,
                "skipped",
                f"record={key}; the live version is no longer tainted",
            )
            self.restores.append(RestoreRecord(key, "skipped", tainted, None, live, seq))
            return
        source = None if tombstone else step.target
        reply = await self.call("store.restore", key=key, base_version=live, source_version=source)
        if not reply.ok:
            raise RepairError(f"restore of {key} failed: {reply.code} {reply.data.get('message')}")
        result_version = str(reply.data["version"])
        mode = "tombstone" if tombstone else "restore"
        seq = await self.log_step(
            mode,
            target,
            "done",
            f"record={key}; {'tombstoned' if tombstone else 'restored'}"
            + (f" to the value of {source}" if source else ""),
            approved_by=None,
        )
        self.restores.append(RestoreRecord(key, mode, tainted, source, result_version, seq))

    # ----- effects ---------------------------------------------------------------------------
    def effect_record(self, ref: str) -> EffectRecord:
        return self.world.outbox.get(task_id_of(ref))

    async def cancel_effect(self, ref: str) -> None:
        record = self.effect_record(ref)
        try:
            self.world.outbox.cancel(record.effect_id)
        except EffectConflictError:
            if self.effect_record(ref).state != "cancelled":
                raise
        seq = await self.log_step(
            "cancel_effect", ref, "done", "cancelled inside its hold window; the bank saw nothing"
        )
        self.effect_repairs[ref] = EffectRepair(ref, "cancelled", "cancel", seq)

    async def compensate_effect(self, ref: str, mode: str, approved_by: str | None) -> None:
        record = self.effect_record(ref)
        key = compensation_key(self.incident.incident_id, self.epoch, ref)
        done = self.world.outbox.compensate(record.effect_id, key)
        async with self.world.core.commit_lock:
            await self.world.core.append_locked(
                [
                    PendingEvent(
                        "effect_compensate",
                        {
                            "effect": ref,
                            "mode": mode,
                            "compensating_effect": None,
                            "external_ref": done.compensation_ref,
                            "outcome": "done",
                        },
                        epoch=self.epoch,
                    )
                ]
            )
        seq = await self.log_step(
            "compensate_effect",
            ref,
            "done",
            f"{mode} of {record.external_ref}: {done.compensation_ref}",
            approved_by=approved_by,
        )
        self.effect_repairs[ref] = EffectRepair(
            ref, "compensated", mode, seq, done.compensation_ref
        )

    # ----- the rest --------------------------------------------------------------------------
    async def open_item(
        self,
        ref: str,
        why: str,
        proposed_action: str,
        *,
        approval: str = "pending",
        amount_minor: int | None = None,
    ) -> None:
        await self.log_step("open_item", ref, "open", f"{why}; proposed: {proposed_action}")
        self.open_items[ref] = OpenItem(ref, why, proposed_action, approval, amount_minor)

    async def depends_on_external_task(self, ref: str, detail: str) -> None:
        """A task that read an external task's tainted output is skipped, not redone (D00-65).

        Logged as a finished `open_item` step, so a second pass skips it."""
        await self.log_step("open_item", ref, "done", detail)

    async def not_redone_task(self, ref: str, detail: str) -> None:
        """An implicit task (an external application's) is not re-run: its owner must (D00-63).

        Logged as a finished `open_item` step, so a second pass skips it."""
        await self.log_step("open_item", ref, "done", detail)

    async def cancel_task(self, ref: str) -> None:
        seq = await self.log_step("cancel_task", ref, "done", "fault-only task cancelled")
        self.cancelled_tasks[ref] = seq
