"""Repair as gateway control-API operations: preview, approve, execute and rollback_agent.

Each long operation returns a job id at once and runs as a task; `job()` reports its progress
(ops_mcp.md: `get_job`). A job that needs an approval stops at `awaiting_approval` and carries on
when `execute` is called again after `approve`. Operations are idempotent: executing a repaired
incident again does nothing (strategy.md rule 3), and a repeated idempotency key returns its job.

`rollback_agent` roots the closure at the agent's tasks, so every output of those tasks is tainted
(rule R5(a)) and the damage is followed downstream; the default is the sound repair, and
`mode="agent_only"` hands the same agent to B1 (baselines.strategies), which undoes the agent's own
writes and nothing else, for comparison.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from baselines.strategies import AgentOnlyUndo, SnapshotRestore
from rippleback.closure import VersionMeta, closure
from rippleback.contain.rooted import agent_roots
from rippleback.effects.outbox import EffectConflictError
from rippleback.gateway import control_incidents
from rippleback.receipt.builder import Bundle, build_bundle
from rippleback.receipt.crypto import LocalWitness
from rippleback.receipt.twin import TwinState

from .executor import Repaired, effect_states, incident_epoch, repair
from .model import Incident
from .planner import plan, preview
from .sim import World

JobStatus = Literal["queued", "running", "awaiting_approval", "done", "error"]


@dataclass(slots=True)
class Job:
    job_id: str
    incident_id: str
    kind: str
    status: JobStatus = "queued"
    progress: str = ""
    result: dict[str, Any] | None = None
    error: dict[str, str] | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"job_id": f"job:{self.job_id}", "status": self.status}
        if self.progress:
            out["progress"] = self.progress
        if self.result is not None:
            out["result"] = self.result
        if self.error is not None:
            out["error"] = self.error
        return out


class _View:
    """The closure view in the shape B1 reads (`baselines.strategies.LedgerView`)."""

    def __init__(self, world: World) -> None:
        self.view = world.view()

    def events_in_seq_order(self) -> Any:  # noqa: ANN401
        return self.view.events_in_seq_order()

    def version(self, version_ref: str) -> VersionMeta | None:
        return self.view.version(version_ref)

    def versions_of(self, record_key: str) -> list[VersionMeta]:
        return [
            VersionMeta(v.ref, v.record_key, v.table, v.op, v.write_seq, v.epoch)
            for v in self.view.versions_of(record_key)
        ]

    def task(self, task_id: str) -> Any:  # noqa: ANN401
        return self.view.task(task_id)

    def effects_of(self, task_id: str) -> Any:  # noqa: ANN401
        return self.view.effects_of(task_id)


class _Recorder:
    """B1's `RepairContext`: it records the calls, and the service applies them afterwards."""

    def __init__(self, epoch: int) -> None:
        self.epoch = epoch
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def restore(self, version_ref: str) -> None:
        self.calls.append(("restore", (version_ref,)))

    def tombstone(self, record_key: str) -> None:
        self.calls.append(("tombstone", (record_key,)))

    def cancel_effect(self, effect_ref: str) -> None:
        self.calls.append(("cancel_effect", (effect_ref,)))

    def compensate_effect(self, effect_ref: str, mode: str) -> None:
        self.calls.append(("compensate_effect", (effect_ref, mode)))

    def open_item(self, ref: str, why: str, proposed_action: str) -> None:
        self.calls.append(("open_item", (ref, why, proposed_action)))


class IncidentBook(dict[str, Incident]):
    """The incidents by id. One the service has not seen is looked up through `loader`, so an
    incident whose fence is in the ledger survives a gateway restart."""

    def __init__(self, loader: Callable[[str], Incident | None]) -> None:
        super().__init__()
        self._loader = loader

    def __missing__(self, key: str) -> Incident:
        incident = self._loader(key)
        if incident is None:
            raise KeyError(key)
        self[key] = incident
        return incident

    def __contains__(self, key: object) -> bool:
        if dict.__contains__(self, key):
            return True
        try:
            self[str(key)]
        except KeyError:
            return False
        return True

    def get(self, key: str, default: Incident | None = None) -> Incident | None:  # type: ignore[override]
        try:
            return self[key]
        except KeyError:
            return default


class RepairService:
    """Incidents, jobs and the repair operations of one gateway in sim mode."""

    def __init__(
        self,
        world: World,
        *,
        signing_key: Ed25519PrivateKey | None = None,
        twin: Callable[[], Awaitable[TwinState | None]] | None = None,
        floor: Callable[[], int] = lambda: 0,
    ) -> None:
        self.world = world
        self.floor = floor
        """The ledger position of the last reset: a rollback of an agent looks at its tasks after
        it, not at the sessions before the reset (those were restored and are not this incident)."""
        self.signing_key = signing_key or Ed25519PrivateKey.generate()
        self.witness = LocalWitness(world.core.gateway_id)
        self.incidents: dict[str, Incident] = IncidentBook(self._from_fence_events)
        self.cancel_roots: set[str] = set()
        self.jobs: dict[str, Job] = {}
        self.by_key: dict[tuple[str, str], str] = {}
        self.bundles: dict[str, Bundle] = {}
        self._twin = twin
        self._n = 0

    # ----- incidents -------------------------------------------------------------------------
    def _from_fence_events(self, incident_id: str) -> Incident | None:
        """An incident known only by its fence events: its roots are the install's roots."""
        installs = [
            e
            for e in self.world.ledger.events()
            if e["kind"] == "fence"
            and e["payload"]["incident_id"] == incident_id  # type: ignore[index]
            and e["payload"]["operation"] == "install"  # type: ignore[index]
        ]
        if not installs:
            return None
        first = installs[-1]
        head = self.world.ledger.head
        last = head.seq if head else int(first["seq"])  # type: ignore[call-overload]
        roots = tuple(str(r) for r in first["payload"]["roots"])  # type: ignore[index]
        return Incident(incident_id, "run_real", roots, 1, int(first["seq"]), (1, last))  # type: ignore[call-overload]

    def open_incident(
        self,
        incident_id: str,
        roots: tuple[str, ...],
        *,
        run_id: str = "run_sim",
        onset_seq: int = 1,
    ) -> Incident:
        head = self.world.ledger.head
        last = head.seq if head else onset_seq
        incident = Incident(incident_id, run_id, roots, onset_seq, last, (1, last))
        self.incidents[incident_id] = incident
        return incident

    def _incident(self, incident_id: str) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise KeyError(incident_id)
        return incident

    # ----- preview and approve ---------------------------------------------------------------
    def preview(self, incident_id: str) -> dict[str, Any]:
        """The counts the console shows before approval, and the hash an approval binds to."""
        incident = self._incident(incident_id)
        epoch = incident_epoch(self.world, incident_id)
        view = self.world.view(below_epoch=epoch)
        roots = [*incident.roots, *self._extension_roots(incident_id)]
        damage = closure(roots, view)
        rplan = plan(
            damage,
            view,
            incident,
            effect_states=effect_states(self.world, damage),
            cancel_root_tasks=incident_id in self.cancel_roots,
            extension_roots=frozenset(self._extension_roots(incident_id)),
        )
        return dict(preview(rplan))

    def _extension_roots(self, incident_id: str) -> list[str]:
        return sorted(
            str(e["payload"]["target"])  # type: ignore[index]
            for e in self.world.ledger.events()
            if e["kind"] == "repair_step"
            and e["payload"]["incident_id"] == incident_id  # type: ignore[index]
            and e["payload"]["step"] == "extend"  # type: ignore[index]
        )

    async def approve(self, incident_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Record an approval (D00-49). Without a `damage_set_hash` it binds to the current plan."""
        self._incident(incident_id)
        if body.get("damage_set_hash") is None:
            body = {**body, "damage_set_hash": self.preview(incident_id)["damage_set_hash"]}
        return await control_incidents.approve(self.world.core, incident_id, body)

    # ----- jobs ------------------------------------------------------------------------------
    def _job(self, incident_id: str, kind: str, key: str | None) -> tuple[Job, bool]:
        if key is not None and (incident_id, key) in self.by_key:
            return self.jobs[self.by_key[(incident_id, key)]], False
        self._n += 1
        job = Job(f"{self._n:06d}", incident_id, kind)
        self.jobs[job.job_id] = job
        if key is not None:
            self.by_key[(incident_id, key)] = job.job_id
        return job, True

    def export(self, incident_id: str) -> dict[str, Any]:
        """The bundle ZIP, base64, with the keys a verifier pins and whether it holds a twin."""
        bundle = self.bundles[incident_id]
        with TemporaryDirectory() as folder:
            path = bundle.write(Path(folder) / "bundle.zip")
            raw = path.read_bytes()
        return {
            "incident_id": bundle.incident_id,
            "bundle_zip_b64": base64.b64encode(raw).decode("ascii"),
            "public_key": bundle.public_key,
            "witness_public_key": bundle.witness_public_key,
            "has_twin": "twin/twin_state.jsonl" in bundle.files,
        }

    def job(self, job_id: str) -> Job:
        return self.jobs[job_id.removeprefix("job:")]

    async def execute(
        self,
        incident_id: str,
        *,
        idempotency_key: str | None = None,
        cancel_root_tasks: bool = False,
    ) -> Job:
        """Run the repair as a job. A plan with an unapproved gated step stops at
        `awaiting_approval`; call `approve` and then `execute` again. With `cancel_root_tasks`
        the incident's root tasks are the fault itself: they are cancelled, not redone."""
        incident = self._incident(incident_id)
        if cancel_root_tasks:
            self.cancel_roots.add(incident_id)
        job, created = self._job(incident_id, "execute_repair", idempotency_key)
        if created:
            job.task = asyncio.create_task(self._run(job, incident, agent_only=None))
        return job

    def _fence_released(self, incident_id: str) -> bool:
        """The incident had a fence and it was released: the repair of it is finished. An incident
        that is merely known (opened from an alert) or whose fence is open is not."""
        fence = self.world.core.containment.fences.fences.get(incident_id)
        if fence is not None:
            return not fence.open
        return any(
            e["kind"] == "fence"
            and e["payload"]["incident_id"] == incident_id  # type: ignore[index]
            and e["payload"]["operation"] == "release"  # type: ignore[index]
            for e in self.world.ledger.events()
        )

    async def rollback_agent(
        self,
        agent_id: str,
        *,
        mode: Literal["sound", "agent_only", "snapshot"] = "sound",
        incident_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Job:
        """Undo an agent's changes and repair what they contaminated (ops_mcp.md)."""
        if incident_id is None and not agent_roots(
            self.world.view(), agent_id, since_seq=self.floor() or None
        ):
            # No task of this agent since the last reset: no fence, no incident, no repair.
            return self._nothing_to_roll_back(agent_id, mode)
        if incident_id is None:
            incident_id = (
                f"rollback-{agent_id}"
                if mode == "sound"
                else f"rollback-{agent_id}-{mode.replace('_', '-')}"
            )
            # An earlier rollback of this agent that is finished (its fence is released) is a
            # different incident: the new one gets its own id, so its steps and receipt are its own.
            base, number = incident_id, 1
            while self._fence_released(incident_id):
                number += 1
                incident_id = f"{base}-{number}"
        if mode != "sound":
            roots = tuple(
                agent_roots(self.world.view(), agent_id, since_seq=self.floor() or None)
            ) or (f"task:{agent_id}",)
        else:
            fence = await self.world.core.containment.fence_agent(
                incident_id, agent_id, since_seq=self.floor() or None
            )
            roots = tuple(fence.roots)
            self.cancel_roots.add(incident_id)
        if incident_id not in self.incidents:
            self.open_incident(incident_id, roots)
        job, created = self._job(incident_id, f"rollback_agent:{mode}", idempotency_key)
        if created:
            job.task = asyncio.create_task(
                self._run(
                    job,
                    self.incidents[incident_id],
                    agent_only=agent_id if mode != "sound" else None,
                    baseline=mode,
                )
            )
        return job

    def _nothing_to_roll_back(self, agent_id: str, mode: str) -> Job:
        self._n += 1
        job = Job(f"{self._n:06d}", f"rollback-{agent_id}", "rollback_agent:none")
        job.status = "done"
        job.result = {
            "incident_id": None,
            "agent_id": agent_id,
            "mode": mode,
            "nothing_to_roll_back": True,
            "receipt_available": False,
            "counts": {},
            "open_items": [],
            "wrong_records_left": 0,
        }
        self.jobs[job.job_id] = job
        return job

    # ----- a root the operator names (R9) ------------------------------------------------------
    def _declared_refs(self, root: str) -> tuple[list[str], int]:
        """The closure roots for a root a judge names, and the seq it began at.
        A task id or `task:<id>`; a record key such as `invoice:INV1` (its live version); a
        `version:`, `document:`, `message:` or `effect:` reference that the ledger holds. Raises
        `LookupError` with a plain sentence when the ledger knows nothing of it."""
        import json

        text = root.strip()
        events = self.world.ledger.events()
        view = self.world.view()
        head, _, tail = text.partition(":")
        if head == "task" or not tail:
            task_id = tail or text
            seqs = [int(e["seq"]) for e in events if e.get("task_id") == task_id]  # type: ignore[call-overload]
            if seqs:
                return [f"task:{task_id}"], min(seqs)
        elif head == "version":
            meta = view.version(text)
            if meta is not None:
                return [text], int(meta.writer_event_seq or 1)
        elif head in ("document", "message", "effect", "config", "queue_item"):
            for event in events:
                if text in json.dumps(event["payload"], default=str):
                    return [text], int(event["seq"])  # type: ignore[call-overload]
        else:
            versions = [v for v in view.versions_of(text) if v.op != "delete"]
            if versions:
                return [versions[-1].ref], int(versions[-1].write_seq)
        raise LookupError(
            f"The ledger holds nothing named {text!r}. Name a task id, a record key such as "
            "invoice:INV000001, or a version, document, message or effect reference from the log."
        )

    async def declare_root(self, root: str, *, idempotency_key: str | None = None) -> Job:
        """Contain and repair from a root the operator names, when no alert named one. The same
        fence, plan, approval and receipt path as `rollback_agent`; the receipt names the root as
        `named_by: operator` (evidence `operator.named_root`)."""
        import re

        refs, onset = self._declared_refs(root)
        incident_id = "declared-" + (re.sub(r"[^A-Za-z0-9._-]+", "-", root.strip()).strip("-")[:48])
        fence = await self.world.core.containment.install_fence(incident_id, refs)
        self.cancel_roots.add(incident_id)
        if incident_id not in self.incidents:
            self.open_incident(incident_id, tuple(fence.roots), onset_seq=onset)
        job, created = self._job(incident_id, "declare_root", idempotency_key)
        if created:
            job.task = asyncio.create_task(
                self._run(job, self.incidents[incident_id], agent_only=None)
            )
        return job

    async def _run(
        self, job: Job, incident: Incident, *, agent_only: str | None, baseline: str = "agent_only"
    ) -> None:
        job.status, job.progress = "running", "repairing"
        try:
            if agent_only is not None:
                result = await self._run_b1(incident, agent_only, baseline)
            else:
                repaired = await repair(
                    self.world,
                    incident,
                    cancel_root_tasks=incident.incident_id in self.cancel_roots,
                )
                result = await self._finish(incident, repaired)
            waiting = [i for i in result["open_items"] if i["approval"] == "pending"]
            job.status = "awaiting_approval" if waiting else "done"
            job.progress = (
                "approve_repair, then execute_repair, to finish the gated steps" if waiting else ""
            )
            job.result = result
        except Exception as error:  # a job reports its failure instead of dying silently
            job.status, job.error = "error", {"code": type(error).__name__, "message": str(error)}

    async def _finish(self, incident: Incident, repaired: Repaired) -> dict[str, Any]:
        known = self.bundles.get(incident.incident_id)
        if repaired.noop and known is not None:
            bundle = known  # nothing changed, so the receipt stands as it is
        else:
            twin = await self._twin() if self._twin is not None else None
            bundle = await build_bundle(
                self.world,
                incident,
                epoch=repaired.ctx.epoch,
                signing_key=self.signing_key,
                witness=self.witness,
                twin=twin,
            )
            self.bundles[incident.incident_id] = bundle
        return {
            "incident_id": incident.incident_id,
            "mode": "sound",
            "receipt_available": True,
            "noop": repaired.noop,
            "counts": bundle.receipt["counts"],
            "open_items": bundle.receipt["open_items"],
        }

    async def _run_b1(
        self, incident: Incident, agent_id: str, baseline: str = "agent_only"
    ) -> dict[str, Any]:
        """`mode="agent_only"` (B1) and `mode="snapshot"` (B2): the baseline's plan, applied through
        the repair context. B2 restores every write after the onset, the first event of the agent's
        first task, whatever task wrote it."""
        from .context import RepairContext

        view = _View(self.world)
        b1_incident = Incident(
            incident.incident_id,
            incident.run_id,
            (agent_id_task(view, agent_id),),
            onset_of(view, agent_id) if baseline == "snapshot" else incident.onset_seq,
            incident.identified_seq,
            incident.log_range,
        )
        recorder = _Recorder(1)
        b1 = SnapshotRestore() if baseline == "snapshot" else AgentOnlyUndo()
        b1.execute(b1.plan(b1_incident, view), recorder)
        epoch = incident_epoch(self.world, incident.incident_id)
        damage_view = self.world.view(below_epoch=epoch)
        damage = closure(list(incident.roots), damage_view)
        ctx = RepairContext(self.world, incident, epoch, damage, damage.damage_set_hash)
        await ctx.open()
        try:
            for name, args in recorder.calls:
                await _apply(ctx, name, args)
        finally:
            await ctx.close()
        result: dict[str, Any] = {
            "incident_id": incident.incident_id,
            "mode": baseline,
            "receipt_available": False,
            "counts": {"steps": len(recorder.calls)},
            "open_items": [],
        }
        twin = await self._twin() if self._twin is not None else None
        if twin is not None:
            # The records that differ from the fault-free run are the ones still wrong.
            now = self.world.records()
            wrong = sorted(
                key for key in {*now, *twin.records} if now.get(key) != twin.records.get(key)
            )
            result["wrong_records_left"] = len(wrong)
            result["wrong_record_keys"] = wrong
            result["wrong_records_basis"] = "difference from the fault-free twin"
        else:
            # No twin ran (the real stack skips it): count the records whose live version is still
            # one the damage set marks as wrong, which is what undoing only the agent left behind.
            left: set[str] = set()
            for ref in damage.refs:
                meta = damage_view.version(ref) if ref.startswith("version:") else None
                if meta is not None and self.world.store.live_version(meta.record_key) == ref:
                    left.add(meta.record_key)
            result["wrong_records_left"] = len(left)
            result["wrong_record_keys"] = sorted(left)
            result["wrong_records_basis"] = (
                "records still holding a version the damage set marks as wrong; no fault-free "
                "twin was run"
            )
        return result


def onset_of(view: _View, agent_id: str) -> int:
    """The seq of the first event of the agent's first task."""
    for event in view.events_in_seq_order():
        if event.agent_id == agent_id and event.task_id is not None:
            return int(event.seq)
    raise KeyError(agent_id)


def agent_id_task(view: _View, agent_id: str) -> str:
    for event in view.events_in_seq_order():
        if event.agent_id == agent_id and event.task_id is not None:
            return str(event.task_id)
    raise KeyError(agent_id)


async def _apply(ctx: Any, name: str, args: tuple[str, ...]) -> None:  # noqa: ANN401
    """Apply one recorded B1 call: B1 names versions and records, the context writes them."""
    store = ctx.world.store
    if name == "restore":
        version = next(v for v in store.versions() if v.version_id == args[0])
        live = store.live_version(version.key)
        reply = await ctx.call(
            "store.restore", key=version.key, base_version=live, source_version=args[0]
        )
        await ctx.log_step(
            "restore", args[0], "done" if reply.ok else "failed", f"record={version.key}; B1"
        )
    elif name == "tombstone":
        live = store.live_version(args[0])
        reply = await ctx.call("store.restore", key=args[0], base_version=live, source_version=None)
        await ctx.log_step(
            "tombstone", args[0], "done" if reply.ok else "failed", f"record={args[0]}; B1"
        )
    elif name == "cancel_effect":
        try:
            await ctx.cancel_effect(args[0])
        except EffectConflictError:
            # B1 only knows how to cancel; a payout the bank already took stays paid.
            await ctx.log_step(
                "cancel_effect", args[0], "failed", "already executed; B1 cannot compensate"
            )
    elif name == "compensate_effect":
        await ctx.compensate_effect(args[0], "refund", None)
    elif name == "open_item":
        await ctx.open_item(args[0], args[1], args[2])
