"""Atomic fence install, extend and release under the gateway's commit lock (tools.md section 10).

Install takes the commit lock that every commit also takes, reads `cutoff_seq` (the seq of the
last committed event), computes C(X) over the events up to it in the epochs below the coming
repair, and appends the `fence` event before it lets go of the lock. So no event after the cutoff
is judged against an older closure, which is the race Theorem 4 closes.

C grows in two ways while the fence stands:

- new roots (an operator, the monitor, or repair's R5(b) task roots): C is recomputed over the log
  at a new cutoff read under the lock, and a `fence` `extend` lists the members it adds;
- a refused call (rules 1 and 2): the call's `tool_result` is an input whose `derived_from` meets
  C, so its task joins C. Nothing else commits, so C grows by exactly that task. The `extend` is
  appended right after the refused call's own events, from the gateway's after-append hook, so its
  `cutoff_seq` covers them and its `damage_set_hash` is the closure over the log up to it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from rippleback.closure import (
    ClosureView,
    DamageSet,
    InMemoryLedgerView,
    LedgerEvent,
    MalformedEventError,
    ObjRef,
    VersionMeta,
    closure,
    damage_set_hash,
    parse_event,
)
from rippleback.gateway.events import EventRefLike, PendingEvent

from .taint import TaintIndex

if TYPE_CHECKING:
    from rippleback.gateway.core import GatewayCore

logger = logging.getLogger(__name__)

RootPicker = Callable[[ClosureView], Iterable[ObjRef]]
VersionTable = Callable[[], Iterable[VersionMeta]]


class FenceError(Exception):
    """A fence operation cannot be done: nothing is logged yet, or no fence is open."""


@dataclass(slots=True)
class Fence:
    """One incident's fence. `index.members` is the current C, joined tasks included."""

    fence_id: str
    incident_id: str
    epoch: int
    roots: tuple[ObjRef, ...]
    cutoff_seq: int
    install_seq: int
    damage: DamageSet
    index: TaintIndex
    tasks_by_agent: dict[str, set[str]] = field(default_factory=dict)
    open: bool = True
    pending: list[ObjRef] = field(default_factory=list)
    regrow: bool = False

    @property
    def damage_set_hash(self) -> str:
        return damage_set_hash(self.index.members)

    def applies_to(self, epoch: int) -> bool:
        """The fence judges work of the epochs its closure reads (closure_spec.md section 2).

        A repair's own tasks run in the fence's epoch or later and are checked by the receipt's
        Merkle, accounting, bank, invariant and twin checks, not by membership (D00-38).
        """
        return self.open and epoch < self.epoch

    def covers_agent(self, agent_id: str) -> bool:
        return self.open and bool(self.tasks_by_agent.get(agent_id))

    def describe(self) -> dict[str, Any]:
        return {
            "fence_id": self.fence_id,
            "incident_id": self.incident_id,
            "status": "open" if self.open else "released",
            "epoch": self.epoch,
            "roots": list(self.roots),
            "cutoff_seq": self.cutoff_seq,
            "install_seq": self.install_seq,
            "members": len(self.index.members),
            "damage_set_hash": self.damage_set_hash,
            "agents": sorted(agent for agent, tasks in self.tasks_by_agent.items() if tasks),
        }


class FenceManager:
    def __init__(self, core: GatewayCore, versions: VersionTable | None = None) -> None:
        self._core = core
        self._versions = versions
        self.fences: dict[str, Fence] = {}
        self._flushing = False
        self._parsed: list[LedgerEvent] = []  # the log as the closure reads it, seq 1 onward

    def set_version_table(self, versions: VersionTable) -> None:
        """Where seeded versions, which have no writer event, are looked up (D00-40)."""
        self._versions = versions

    def open_fences(self) -> list[Fence]:
        return [fence for fence in self.fences.values() if fence.open]

    # ----- install and extend ------------------------------------------------------------------

    async def install(
        self, incident_id: str, roots: Iterable[ObjRef] = (), *, pick: RootPicker | None = None
    ) -> Fence:
        """Install the incident's fence, or extend it with more roots. Idempotent.

        `pick` chooses extra roots from the view read under the lock (the closure rooted at an
        agent uses it, so its roots and its cutoff are the same position).
        """
        async with self._core.commit_lock:
            return await self.install_locked(incident_id, roots, pick=pick)

    async def install_locked(
        self, incident_id: str, roots: Iterable[ObjRef] = (), *, pick: RootPicker | None = None
    ) -> Fence:
        head = self._core.ledger.head
        if head is None:
            raise FenceError("the log is empty, so there is nothing to fence")
        current = self.fences.get(incident_id)
        if current is not None and not current.open:
            current = None  # a released incident fenced again starts a new fence
        cutoff = head.seq
        view = self._view(cutoff, current.epoch if current else None)
        wanted = set(roots) | set(pick(view) if pick else ())
        all_roots = tuple(sorted(wanted | set(current.roots if current else ())))
        if current is not None and set(all_roots) == set(current.roots) and not current.regrow:
            return current
        damage = closure(all_roots, view)
        index = TaintIndex.build(damage, view)
        if current is None:
            fence = Fence(
                self._core.mint("fence"),
                incident_id,
                view.epoch,
                all_roots,
                cutoff,
                0,
                damage,
                index,
            )
            added = sorted(index.members)
            operation = "install"
        else:
            fence = current
            for ref, causes in current.index.joined.items():
                if ref not in index.members:  # cannot happen when the joins were exact
                    logger.error(
                        "joined task missing from the recomputed closure", extra={"ref": ref}
                    )
                    index.join(ref.split(":", 1)[1], causes)
            added = sorted(index.members - current.index.members)
            fence.roots, fence.damage, fence.index, fence.cutoff_seq = (
                all_roots,
                damage,
                index,
                cutoff,
            )
            fence.regrow, fence.pending = False, []
            operation = "extend"
        fence.tasks_by_agent = _tasks_by_agent(index.members, view, fence.tasks_by_agent)
        seq = await self._append(fence, operation, cutoff, added)
        if operation == "install":
            fence.install_seq = seq
        self.fences[incident_id] = fence
        logger.warning(
            "fence %s",
            operation,
            extra={
                "incident_id": incident_id,
                "seq": seq,
                "cutoff_seq": cutoff,
                "added": len(added),
            },
        )
        return fence

    def join(self, fence: Fence, task_id: str, agent_id: str, causes: Sequence[ObjRef]) -> None:
        """A refused call made a clean task tainted; extend after the refusal commits."""
        if fence.index.join(task_id, causes):
            fence.pending.append(f"task:{task_id}")
            fence.tasks_by_agent.setdefault(agent_id, set()).add(task_id)

    async def after_append(self) -> None:
        """The gateway's after-append hook, under the commit lock: log the pending growth."""
        if self._flushing:
            return
        self._flushing = True
        try:
            for fence in self.open_fences():
                if fence.regrow:
                    await self.install_locked(fence.incident_id)
                elif fence.pending:
                    head = self._core.ledger.head
                    assert head is not None
                    added, fence.pending = sorted(fence.pending), []
                    fence.cutoff_seq = head.seq
                    await self._append(fence, "extend", head.seq, added)
        finally:
            self._flushing = False

    # ----- release -----------------------------------------------------------------------------

    async def release(self, incident_id: str) -> tuple[Fence, bool]:
        """Release the incident's fence (repair calls it after its verify step). Idempotent:
        returns the fence and whether this call released it."""
        async with self._core.commit_lock:
            fence = self.fences.get(incident_id)
            if fence is None:
                raise FenceError(f"incident {incident_id} has no fence")
            if not fence.open:
                return fence, False
            await self._append(fence, "release", None, None)
            fence.open = False
            logger.warning("fence released", extra={"incident_id": incident_id})
            return fence, True

    # ----- helpers -----------------------------------------------------------------------------

    def restore(self) -> dict[str, bool]:
        """Rebuild the open fences from the `fence` events of the ledger, after a restart.

        A fence is its roots and its last cutoff: the closure over the log up to that cutoff, in
        the epochs below the fence's, is the fence's C, including tasks that joined after a
        refusal (their refused `tool_result` is an input the closure counts). The result for each
        incident is whether the rebuilt `damage_set_hash` equals the one the last fence event
        recorded; a fence that does not match is still installed, and the mismatch is logged.
        """
        by_incident: dict[str, list[Any]] = {}
        for event in self._core.ledger.events():
            if event["kind"] == "fence":
                payload = event["payload"]
                by_incident.setdefault(str(payload["incident_id"]), []).append(event)  # type: ignore[index]
        matched: dict[str, bool] = {}
        for incident_id, events in by_incident.items():
            last = events[-1]
            if last["payload"]["operation"] == "release":
                continue
            first = [e for e in events if e["payload"]["operation"] == "install"][-1]
            epoch = self._view(int(first["payload"]["cutoff_seq"]), None).epoch
            roots = tuple(str(r) for r in last["payload"]["roots"])
            cutoff = int(last["payload"]["cutoff_seq"])
            view = self._view(cutoff, epoch)
            damage = closure(roots, view)
            index = TaintIndex.build(damage, view)
            fence = Fence(
                str(first["payload"]["fence_id"]),
                incident_id,
                epoch,
                roots,
                cutoff,
                int(first["seq"]),
                damage,
                index,
            )
            fence.tasks_by_agent = _tasks_by_agent(index.members, view, {})
            self.fences[incident_id] = fence
            matched[incident_id] = fence.damage_set_hash == last["payload"]["damage_set_hash"]
            logger.warning(
                "fence restored",
                extra={"incident_id": incident_id, "matches_log": matched[incident_id]},
            )
        return matched

    def record(self, bodies: Sequence[Mapping[str, object]], refs: Sequence[EventRefLike]) -> None:
        """Parse each appended event once, so an install does not re-read and re-parse the log.

        Events appended by anything other than this gateway leave a gap that `_events` fills from
        the ledger at the next install.
        """
        self._supersede(bodies)
        for body, ref in zip(bodies, refs, strict=True):
            if ref.seq != len(self._parsed) + 1:
                return
            try:
                self._parsed.append(parse_event({**body, "seq": ref.seq}))
            except MalformedEventError:
                logger.error(
                    "unparsable event; the next install re-reads it", extra={"seq": ref.seq}
                )
                return

    def _supersede(self, bodies: Sequence[Mapping[str, object]]) -> None:
        """An epoch-0 tombstone committed while a fence stands is clean (rule 2 refuses a tainted
        output), so it ends the R4(b) witnesses of its record in every open fence (D00-58)."""
        for body in bodies:
            payload = body.get("payload")
            if body.get("kind") != "write" or body.get("epoch", 0) != 0:
                continue
            if isinstance(payload, Mapping) and payload.get("op") == "delete":
                key = payload.get("record_key")
                if isinstance(key, str):
                    for fence in self.open_fences():
                        fence.index.supersede(key)

    def _events(self, cutoff: int) -> list[LedgerEvent]:
        missing = cutoff - len(self._parsed)
        if missing > 0:
            for body in self._core.ledger.events(len(self._parsed) + 1, cutoff):
                self._parsed.append(parse_event(body))
        return self._parsed[:cutoff]

    def _view(self, cutoff: int, epoch: int | None) -> InMemoryLedgerView:
        versions = list(self._versions()) if self._versions else []
        return InMemoryLedgerView(self._events(cutoff), versions=versions, below_epoch=epoch)

    async def _append(
        self, fence: Fence, operation: str, cutoff: int | None, added: list[ObjRef] | None
    ) -> int:
        payload: dict[str, Any] = {
            "fence_id": fence.fence_id,
            "incident_id": fence.incident_id,
            "operation": operation,
            "cutoff_seq": cutoff,
            "damage_set_hash": fence.damage_set_hash,
            "roots": list(fence.roots),
        }
        if added is not None:
            payload["members_added"] = added
        refs = await self._core.append_locked([PendingEvent("fence", payload)])
        return refs[-1].seq


def _tasks_by_agent(
    members: Iterable[ObjRef], view: ClosureView, previous: dict[str, set[str]]
) -> dict[str, set[str]]:
    by_agent: dict[str, set[str]] = {agent: set(tasks) for agent, tasks in previous.items()}
    for ref in members:
        if ref.startswith("task:"):
            info = view.task(ref.split(":", 1)[1])
            if info is not None and info.agent_id is not None:
                by_agent.setdefault(info.agent_id, set()).add(info.task_id)
    return by_agent
