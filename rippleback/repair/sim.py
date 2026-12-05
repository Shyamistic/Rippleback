"""Simulation mode: the real GatewayCore, the real store, the effect server, the outbox and a bank.

One `World` is what repair runs against in tests, in the twin and in the finale's sim runs. Nothing
here is a fake of the thing under test: tool calls go through `GatewayCore.call_tool`, records live
in the W02 `Store` (in memory, or on PostgreSQL through `PostgresStore`), effects go to the W04
outbox and the mock bank, and the log is the W01 hash-chained ledger. Scripted agents are programs
(`repair.runtime`): deterministic functions of what their calls return, so a redo can run
them again.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.closure import InMemoryLedgerView, VersionMeta, parse_event
from rippleback.closure.events import WriteOp
from rippleback.effects import MockBank, Outbox
from rippleback.effects.outbox import EffectRecord
from rippleback.effects.server import EffectsServer
from rippleback.gateway._fakes import FakeDocumentStore
from rippleback.gateway.core import GatewayCore
from rippleback.gateway.events import PendingEvent
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.sources import IdSource
from rippleback.gateway.tokens import AgentIdentity, TokenService
from rippleback.gateway.upstream import UpstreamConfig, UpstreamPool
from rippleback.ledger import InMemoryLedger
from rippleback.store import Store, StoreServer

from .runtime import PROTOCOL, CallRecord, Program, Reply, TaskBook, TaskRun
from .unrecorded import Unrecorded

START = datetime(2026, 11, 27, 9, 0, 0, tzinfo=UTC)


class WorldClock:
    """One injectable clock for the gateway and the effect services (RULES.md section 4)."""

    def __init__(self, start: datetime = START) -> None:
        self.current = start

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class LiveSession:
    """A program's tool handle in the original run: every call goes through the gateway."""

    def __init__(self, world: World, run: TaskRun, identity: AgentIdentity) -> None:
        self._world, self.run, self._identity = world, run, identity
        self.task_id, self.agent_id = run.task_id, run.agent_id

    async def call(self, tool: str, **arguments: object) -> Reply:
        core = self._world.core
        head = core.ledger.head
        before = head.seq if head else 0
        result = await core.call_tool(self._identity, tool, arguments, protocol_version=PROTOCOL)
        reply = Reply.of(result)
        # Other tasks may append meanwhile, so find this call's group by its own events.
        mine = [e for e in core.ledger.events(before + 1) if e["task_id"] == self.task_id]
        call = next(e for e in mine if e["kind"] == "tool_call")
        call_id = call["payload"]["call_id"]  # type: ignore[index]
        done = next(
            e
            for e in mine
            if e["kind"] == "tool_result" and e["payload"]["call_id"] == call_id  # type: ignore[index]
        )
        self.run.calls.append(
            CallRecord(tool, dict(arguments), reply, int(call["seq"]), int(done["seq"]))  # type: ignore[call-overload]
        )
        return reply


@dataclass(slots=True)
class World:
    """The gateway, the store and the effect stack under one clock."""

    core: GatewayCore
    store: Store
    outbox: Outbox
    bank: MockBank
    effects: EffectsServer
    clock: WorldClock
    book: TaskBook
    ledger: InMemoryLedger
    signing_key: Ed25519PrivateKey
    _unrecorded: Unrecorded | None = field(default=None, init=False, repr=False)

    # ----- setup -----------------------------------------------------------------------------
    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        *,
        store: Store | None = None,
        pay_hold: timedelta = timedelta(seconds=60),
        gateway_id: str = "rb-gw-sim-1",
    ) -> AsyncIterator[World]:
        clock = WorldClock()
        store = store or Store()
        bank = MockBank(clock=clock)
        holder: dict[str, GatewayCore] = {}

        def releasable(record: EffectRecord) -> bool:
            core = holder.get("core")
            if core is None:
                return True
            return core.containment.effect_releasable(
                f"effect:{record.effect_id}",
                kind=record.kind,
                effect_class=record.effect_class,
                agent_id=None,
            )

        outbox = Outbox(clock=clock, bank=bank, release_gate=releasable)
        effects = EffectsServer(outbox, pay_hold=pay_hold)
        store_server = StoreServer(store)
        servers = {"store": store_server.app, "effects": effects.app}
        ledger = InMemoryLedger()
        ids = IdSource("sim")
        signing_key = Ed25519PrivateKey.generate()
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(store_server.running())
            await stack.enter_async_context(effects.running())
            pool = UpstreamPool(
                [
                    UpstreamConfig(name="store", url="http://store:8090/mcp", trusted=True),
                    UpstreamConfig(name="effects", url="http://effects:8091/mcp", trusted=True),
                ],
                lambda config: httpx2.ASGITransport(app=servers[config.name]),
            )
            core = GatewayCore(
                gateway_id=gateway_id,
                tokens=TokenService(
                    audience=gateway_id, signing_key=signing_key, clock=clock, ids=ids
                ),
                registry=ToolRegistry(),
                upstreams=pool,
                ledger=ledger,
                documents=FakeDocumentStore(),
                clock=clock,
                ids=ids,
            )
            holder["core"] = core
            world = cls(core, store, outbox, bank, effects, clock, TaskBook(), ledger, signing_key)
            core.containment.fences._versions = world.version_table
            async with core.running():
                try:
                    yield world
                finally:
                    outbox.close()
                    bank.close()

    def seed(self, table: str, key: str, value: Mapping[str, Any]) -> str:
        """State that exists before the run: the version has no writer event (D00-40)."""
        return str(self.store.create_with_key(table, key, dict(value))["version"])

    # ----- running agents --------------------------------------------------------------------
    async def run_task(
        self, agent_id: str, role: str, program: Program, *, step_seconds: float = 1.0
    ) -> TaskRun:
        """Start a task for the agent, run its program through the gateway, end the task."""
        grant = await self.core.start_task(agent_id, role)
        assert grant is not None
        identity = self.core.tokens.verify(grant.token, declared_agent=agent_id)
        run = TaskRun(grant.task_id, agent_id, role, program, config_version=grant.config_version)
        self.book.add(run)
        session = LiveSession(self, run, identity)
        try:
            await program(session)
            await self.core.end_task(identity, "ok")
        except BaseException:
            await self.core.end_task(identity, "error")
            raise
        self.clock.advance(step_seconds)
        return run

    # ----- effects ---------------------------------------------------------------------------
    def unrecorded(self) -> Unrecorded:
        """The held effects the ledger has no `effect_submit` for are never released (D00-68)."""
        if self._unrecorded is None:
            self._unrecorded = Unrecorded(self.core.ledger)
        return self._unrecorded

    async def release_due(self) -> list[EffectRecord]:
        """Release held effects whose window ended and the fence allows; log each release."""
        async with self.core.commit_lock:
            refused = self.unrecorded().refused(r.effect_id for r in self.outbox.pending())
            alerts = self.unrecorded().alerts(refused)  # fail closed (D00-68)
            if alerts:
                await self.core.append_locked(alerts)
            released = self.outbox.release_due(lambda record: record.effect_id not in refused)
            for record in released:
                await self.core.append_locked(
                    [
                        PendingEvent(
                            "effect_release",
                            {
                                "effect": f"effect:{record.effect_id}",
                                "outcome": "executed" if record.external_ref else "failed",
                                "external_ref": record.external_ref,
                            },
                        )
                    ]
                )
        return released

    # ----- reading the log -------------------------------------------------------------------
    def version_table(self) -> list[VersionMeta]:
        """Every version the store holds, as the closure's version table (D00-40)."""
        writers = self.writer_seqs()
        table: list[VersionMeta] = []
        for version in self.store.versions():
            op: WriteOp = (
                "delete"
                if version.value is None
                else "create"
                if version.previous is None
                else "update"
            )
            table.append(
                VersionMeta(
                    version.version_id,
                    version.key,
                    version.table,
                    op,
                    writers.get(version.version_id),
                )
            )
        return table

    def writer_seqs(self) -> dict[str, int]:
        """Version id to the seq of the gateway `write` event that produced it."""
        return {
            str(e["payload"]["version"]): int(e["seq"])  # type: ignore[index,call-overload]
            for e in self.ledger.events()
            if e["kind"] == "write"
        }

    def view(self, *, below_epoch: int | None = None) -> InMemoryLedgerView:
        """The closure view of the log so far, for the repair epoch `below_epoch`."""
        bodies = [parse_event(e) for e in self.ledger.events()]
        return InMemoryLedgerView(bodies, versions=self.version_table(), below_epoch=below_epoch)

    def state(self) -> dict[str, dict[str, Any]]:
        """The live, non-deleted records: key to value."""
        out: dict[str, dict[str, Any]] = {}
        for key in sorted({v.key for v in self.store.versions()}):
            live = self.store.live_version(key)
            record = next((v for v in self.store.versions(key) if v.version_id == live), None)
            if record is not None and record.value is not None:
                out[key] = dict(record.value)
        return out

    def records(self) -> dict[str, tuple[str, dict[str, Any]]]:
        """The live, non-deleted records: key to (table, value). The twin compares these."""
        out: dict[str, tuple[str, dict[str, Any]]] = {}
        for key in sorted({v.key for v in self.store.versions()}):
            live = self.store.live_version(key)
            record = next((v for v in self.store.versions(key) if v.version_id == live), None)
            if record is not None and record.value is not None:
                out[key] = (record.table, dict(record.value))
        return out

    async def raise_alert(
        self, incident_id: str, roots: tuple[str, ...], *, detector: str, detail: str
    ) -> int:
        """Append the lert that names the incident's roots (decision D00-28: the stopwatch's
        identified point). The monitor does this in a run; sim tests call it directly."""
        payload: dict[str, Any] = {
            "alert_id": self.core.mint("al"),
            "incident_id": incident_id,
            "signals": [
                {"detector": detector, "strength": "hard", "detail": detail, "subject": roots[0]}
            ],
            "action": "hold",
            "root_candidates": [{"ref": r, "score": 1.0, "basis": detector} for r in roots],
        }
        async with self.core.commit_lock:
            [ref] = await self.core.append_locked([PendingEvent("alert", payload)])
        return int(ref.seq)
