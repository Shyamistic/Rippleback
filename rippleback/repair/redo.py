"""Suffix redo with as-of serving (strategy.md rule 7, decisions D00-46 and D00-57).

A redo starts at a task's first tainted input. The original's calls before it are replayed from the
transcript and not run again, so a partly tainted task never pays twice. From there the program
runs live, and its j-th call is aligned with the j-th call of the original's suffix. A read is
served as of the aligned call's position: each record reads as the latest version written before
that position that is not tainted, or that a redo call aligned earlier wrote; a tainted version
that no redo rewrote does not exist in the repaired history. `redo()` serves the calls of all specs
together in increasing order of aligned position, ties broken by the original task's reference, so
a redone task that reads what another redone task writes sees the writer's redo (Theorem 2(b)).
Effects submitted by a redo carry `rb-repair:<incident>:<epoch>:<original task id>:<k>` (D00-47).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from rippleback.closure import Footprint
from rippleback.gateway.tokens import AgentIdentity

from .context import RepairContext
from .model import RedoOutcome, RedoSpec, RepairError, repair_key, task_id_of
from .runtime import PROTOCOL, CallRecord, Reply, TaskRun

READS = frozenset({"store.get", "store.get_many", "store.query"})
EFFECT_TOOLS = frozenset({"bank.payout", "bank.transfer", "mail.send", "report.publish"})
SERVED_FROM_ORIGINAL = frozenset({"queue.claim", "queue.complete"})
"""Queue calls a redone container task repeats: the item it claimed is the item it reprocesses."""
WRITES = frozenset({"store.write", "store.create", "store.delete"})


@dataclass(order=True)
class _Pending:
    pos: float
    order: str
    seq: int = field(compare=True)
    session: RedoSession = field(compare=False)
    tool: str = field(compare=False)
    arguments: dict[str, Any] = field(compare=False)
    future: asyncio.Future[Reply] = field(compare=False)
    original: CallRecord | None = field(compare=False, default=None)


class RedoSession:
    """The tool handle of one redone task."""

    def __init__(
        self,
        scheduler: RedoScheduler,
        spec: RedoSpec,
        original: TaskRun,
        redo: TaskRun,
        identity_task: str,
    ) -> None:
        self.task_id, self.agent_id = redo.task_id, redo.agent_id
        self.scheduler, self.spec, self.original, self.redo_run = scheduler, spec, original, redo
        self.start = original.suffix_start(spec.from_seq)
        self.suffix = original.calls[self.start :]
        self.index = 0  # calls made so far
        self.effects = 0
        self.last_pos = float(spec.from_seq)

    async def call(self, tool: str, **arguments: object) -> Reply:
        j = self.index
        self.index += 1
        if j < self.start:  # the kept prefix: replayed from the transcript, not run again
            return self.original.calls[j].reply
        i = j - self.start
        if i < len(self.suffix):
            pos = float(self.suffix[i].first_seq)
            original: CallRecord | None = self.suffix[i]
            if tool in SERVED_FROM_ORIGINAL and self.suffix[i].tool == tool:
                return self.suffix[i].reply
        else:
            pos = self.last_pos + 0.001
            original = None
        self.last_pos = pos
        return await self.scheduler.submit(self, pos, tool, dict(arguments), original)


class RedoScheduler:
    """Runs the redo of every spec together, one call at a time, in aligned order."""

    def __init__(self, ctx: RepairContext, specs: Sequence[RedoSpec]) -> None:
        self.ctx, self.specs = ctx, list(specs)
        self._pending: list[_Pending] = []
        self._finished = 0
        self._changed = asyncio.Event()
        self._counter = 0
        self.runs: dict[str, TaskRun] = {}

    async def submit(
        self,
        session: RedoSession,
        pos: float,
        tool: str,
        arguments: dict[str, Any],
        original: CallRecord | None,
    ) -> Reply:
        future: asyncio.Future[Reply] = asyncio.get_running_loop().create_future()
        self._counter += 1
        self._pending.append(
            _Pending(
                pos, session.spec.task, self._counter, session, tool, arguments, future, original
            )
        )
        self._changed.set()
        return await future

    async def run(self) -> tuple[RedoOutcome, ...]:
        """Redo every spec; return the outcome of each in spec order."""
        ctx = self.ctx
        core, book = ctx.world.core, ctx.world.book
        sessions: list[RedoSession] = []
        identities = []
        for spec in self.specs:
            original = book.get(task_id_of(spec.task))
            grant = await core.start_task(
                original.agent_id,
                original.role,
                redo_of=spec.task,
                epoch=ctx.epoch,
                config_version=original.config_version,
            )
            assert grant is not None
            identity = core.tokens.verify(grant.token, declared_agent=original.agent_id)
            redo = TaskRun(
                grant.task_id,
                original.agent_id,
                original.role,
                original.program,
                epoch=ctx.epoch,
                redo_of=spec.task,
                config_version=original.config_version,
            )
            book.add(redo)
            self.runs[spec.task] = redo
            sessions.append(RedoSession(self, spec, original, redo, grant.task_id))
            identities.append(identity)
        self._identities = {s.task_id: i for s, i in zip(sessions, identities, strict=True)}
        tasks = [asyncio.create_task(self._drive(s)) for s in sessions]
        await self._serve(len(tasks))
        await asyncio.gather(*tasks)
        outcomes: list[RedoOutcome] = []
        view = ctx.world.view(below_epoch=ctx.epoch + 1)
        for spec, session in zip(self.specs, sessions, strict=True):
            await core.end_task(self._identities[session.task_id], "ok")
            seq = await ctx.log_step(
                "redo_task",
                spec.task,
                "done",
                f"redone as task:{session.task_id} with a fresh context; reads served as of the "
                f"original position with repairs overlaid",
                from_seq=spec.from_seq,
                redo_task=f"task:{session.task_id}",
            )
            ctx.redone[spec.task] = (f"task:{session.task_id}", spec.from_seq, seq)
            outcomes.append(
                RedoOutcome(
                    spec.task, f"task:{session.task_id}", view.footprint(session.task_id, 1)
                )
            )
        return tuple(outcomes)

    async def _drive(self, session: RedoSession) -> None:
        try:
            await session.original.program(session)
        finally:
            self._finished += 1
            self._changed.set()

    async def _serve(self, total: int) -> None:
        while self._finished < total:
            while len(self._pending) + self._finished < total:
                self._changed.clear()
                await self._changed.wait()
            if not self._pending:
                break
            item = min(self._pending)
            self._pending.remove(item)
            try:
                item.future.set_result(await self._execute(item))
            except Exception as error:  # a failed call reaches the program as an exception
                item.future.set_exception(error)
            await asyncio.sleep(0)

    # ----- one call --------------------------------------------------------------------------
    async def _execute(self, item: _Pending) -> Reply:
        ctx = self.ctx
        session, tool, args = item.session, item.tool, dict(item.arguments)
        identity = self._identities[session.task_id]
        core = ctx.world.core
        if tool in READS:
            return await self._as_of(session, identity, item.pos, tool, args)
        if tool in EFFECT_TOOLS:
            session.effects += 1
            args["idempotency_key"] = repair_key(
                ctx.incident.incident_id, ctx.epoch, session.spec.task, session.effects
            )
        if tool == "store.write" or tool == "store.delete":
            live = ctx.world.store.live_version(str(args["key"]))
            if live is not None:
                args["base_version"] = live
        result = await core.call_tool(
            identity, tool, args, protocol_version=PROTOCOL, bypass_router=True
        )
        reply = Reply.of(result)
        if reply.ok and tool in WRITES and "version" in reply.data:
            key = str(reply.data.get("key", args.get("key")))
            ctx.redo_writes.setdefault(key, []).append((item.pos, str(reply.data["version"])))
        return reply

    async def _as_of(
        self,
        session: RedoSession,
        identity: AgentIdentity,
        pos: float,
        tool: str,
        args: dict[str, Any],
    ) -> Reply:
        ctx = self.ctx
        core = ctx.world.core
        if tool == "store.query":
            table = str(args["table"])
            versions = {
                key: v
                for key in sorted({x.key for x in ctx.world.store.versions() if x.table == table})
                if (v := self.version_as_of(key, pos)) is not None
            }
            result = await core.call_tool(
                identity,
                "store.query_as_of",
                {"table": table, "predicate": args.get("predicate") or {}, "versions": versions},
                protocol_version=PROTOCOL,
                bypass_router=True,
            )
            return Reply.of(result)
        keys = [str(args["key"])] if tool == "store.get" else [str(k) for k in args["keys"]]
        wanted = {key: self.version_as_of(key, pos) for key in keys}
        result = await core.call_tool(
            identity,
            "store.get_many_as_of",
            {"versions": wanted},
            protocol_version=PROTOCOL,
            bypass_router=True,
        )
        reply = Reply.of(result)
        if tool == "store.get_many" or not reply.ok:
            return reply
        records = reply.data.get("records", [])
        if not records:
            return Reply(
                False, {"error": "RB_NOT_FOUND", "message": f"no record {keys[0]}"}, "RB_NOT_FOUND"
            )
        return Reply(True, {"record": records[0]["record"], "version": records[0]["version"]})

    def version_as_of(self, key: str, pos: float) -> str | None:
        """The version of `key` the repaired history holds at `pos` (None: the record is absent)."""
        ctx = self.ctx
        view = ctx.view()
        candidates: list[tuple[float, str]] = [
            (float(v.write_seq), v.ref)
            for v in view.versions_of(key)
            if v.write_seq < pos and v.ref not in ctx.damage
        ]
        candidates += [(p, v) for p, v in ctx.redo_writes.get(key, ()) if p < pos]
        if candidates:
            return max(candidates)[1]
        history = ctx.world.store.versions(key)
        writers = ctx.world.writer_seqs()
        first = history[0] if history else None
        if first is not None and first.version_id not in writers:
            return first.version_id  # seeded before the run
        return None


def differences(original: Footprint, redone: Footprint) -> dict[str, set[Any]]:
    """The footprint differences of closure_spec.md section 5.1 step 2, by dimension."""
    out: dict[str, set[Any]] = {
        "writes": set(original.writes) ^ set(redone.writes),
        "present": set(original.found_present) ^ set(redone.found_present),
        "absent": set(original.found_absent) ^ set(redone.found_absent),
        "messages": set(original.messages) ^ set(redone.messages),
        "effects": set(original.effects) ^ set(redone.effects),
        "spawns": set(original.spawns) ^ set(redone.spawns),
    }
    return {name: value for name, value in out.items() if value}


__all__ = ["RedoScheduler", "RedoSession", "RepairError", "differences"]
