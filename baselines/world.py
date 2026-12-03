"""Run a baseline on the simulation `World`: the asynchronous repair context.

The strategies in `baselines.strategies` plan from the ledger view and call a context. This
context performs each step the way a repair does, through the real gateway: record writes are
`store.restore` calls of a repair task, effect steps go through the outbox, containment goes
through `Containment`, and every step is a `repair_step` event of a new epoch (strategy.md rule 2).
It never reads the fault manifest or the twin (rule 4).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from rippleback.closure import DamageSet
from rippleback.repair.context import RepairContext
from rippleback.repair.executor import incident_epoch
from rippleback.repair.model import RepairError, task_id_of
from rippleback.repair.runtime import TaskRun
from rippleback.repair.sim import LiveSession, World

from .strategies import REGISTRY, Incident, StrategyResult


@dataclass
class WorldContext:
    """The write side of one baseline run on a `World`."""

    world: World
    incident: Incident
    epoch: int
    inner: RepairContext
    redone: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @classmethod
    @asynccontextmanager
    async def open(cls, world: World, incident: Incident) -> AsyncIterator[WorldContext]:
        epoch = incident_epoch(world, incident.incident_id)
        inner = RepairContext(world, incident, epoch, DamageSet((), (), None), "baseline")
        await inner.open()
        try:
            yield cls(world, incident, epoch, inner)
        finally:
            await inner.close()

    # ----- records -------------------------------------------------------------------------
    def _key_of(self, version_ref: str) -> str:
        for version in self.world.store.versions():
            if version.version_id == version_ref:
                return str(version.key)
        raise RepairError(f"unknown version {version_ref}")

    async def _put_back(self, key: str, source: str | None, step: str, target: str) -> None:
        live = self.world.store.live_version(key)
        if live is None:
            await self.inner.log_step(step, target, "skipped", f"record={key}; never written")
            return
        reply = await self.inner.call(
            "store.restore", key=key, base_version=live, source_version=source
        )
        if not reply.ok:
            raise RepairError(f"restore of {key} failed: {reply.code}")
        await self.inner.log_step(step, target, "done", f"record={key}")

    async def restore(self, version_ref: str) -> None:
        await self._put_back(self._key_of(version_ref), version_ref, "restore", version_ref)

    async def tombstone(self, record_key: str) -> None:
        await self._put_back(record_key, None, "tombstone", record_key)

    # ----- effects -------------------------------------------------------------------------
    async def cancel_effect(self, effect_ref: str) -> None:
        await self.inner.cancel_effect(effect_ref)

    async def compensate_effect(self, effect_ref: str, mode: str) -> None:
        await self.inner.compensate_effect(effect_ref, mode, None)

    async def open_item(self, ref: str, why: str, proposed_action: str) -> None:
        await self.inner.open_item(ref, why, proposed_action, approval="not_required")

    # ----- containment ---------------------------------------------------------------------
    async def quarantine(self, agent_id: str) -> None:
        await self.world.core.containment.quarantine(agent_id, "baseline containment")
        await self.inner.log_step("quarantine", f"agent:{agent_id}", "done", "tokens suspended")

    async def install_fence(self) -> None:
        roots = list(self.incident.roots)
        await self.world.core.containment.install_fence(self.incident.incident_id, roots)
        await self.inner.log_step(
            "quarantine", f"incident:{self.incident.incident_id}", "done", "fence installed"
        )

    # ----- rerun ---------------------------------------------------------------------------
    async def redo_task(self, task_ref: str, from_seq: int | None) -> None:
        """Rerun the whole task as a new task of this epoch: same agent, same program, a fresh
        context, reading current state (strategy.md rule 7: a whole-task rerun passes the task's
        first event). A rerun that cannot start or raises is a failed step."""
        original = self.world.book.get(task_id_of(task_ref))
        core = self.world.core
        grant = await core.start_task(
            original.agent_id, original.role, epoch=self.epoch, redo_of=task_ref
        )
        if grant is None:
            raise RepairError(f"task {task_ref} could not start (agent contained)")
        identity = core.tokens.verify(grant.token, declared_agent=original.agent_id)
        run = TaskRun(
            grant.task_id,
            original.agent_id,
            original.role,
            original.program,
            epoch=self.epoch,
            redo_of=task_ref,
            config_version=grant.config_version,
        )
        self.world.book.add(run)
        try:
            await original.program(LiveSession(self.world, run, identity))
        except BaseException:
            await core.end_task(identity, "error")
            raise
        await core.end_task(identity, "ok")
        self.redone.append(grant.task_id)
        await self.inner.log_step(
            "redo_task", task_ref, "done", f"whole task rerun as task:{grant.task_id}"
        )


async def run_baseline(world: World, name: str, incident: Incident) -> StrategyResult:
    """Plan the named baseline on the world's view and execute it on the world."""
    strategy = REGISTRY[name]()
    plan = strategy.plan(incident, world.view())
    async with WorldContext.open(world, incident) as ctx:
        return await strategy.execute_async(plan, ctx)
