"""The ops backend over the four-agent demo slice (W05 agents, fake gateway, G1 workload).

Serves the tools this slice can really back: watching agents and their actions, alerts from the
stand-in document scanner, health, quarantine and release, tasks, documents, a damage-set preview
from named roots (W06's closure over the slice ledger), and a known-state reset. Incidents, repair,
receipts and the red-team surfaces need the real gateway, containment, repair and harness wiring
(W03, W07 to W09, W32) and are not offered here (OPS-03).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

import anyio
from anyio.abc import TaskGroup

from agents.runtime import GatewayConnection

from ..backend import ActionLogQuery, OpsBackend, StoredDocument
from ..clock import Clock, SystemClock
from ..config import SliceSettings
from ..envelope import JsonObject, invalid_input, not_found, quote_id
from ..jobs import JobWork, ProgressFn
from ..pagination import SeqPage, Window, slice_newest_first
from .damage import DamagePreview, SliceFacts, UnknownRootError
from .driver import AGENT_IDS, SliceDriver, config_version
from .host import SliceHost
from .recorder import RecordingGateway, SliceLog, safe
from .seed import DEMO_SEED_NAME, DemoSeed, build_demo_seed

logger = logging.getLogger("rippleback.ops.slice")

CAPABILITIES: Final = frozenset(
    {
        "list_agents",
        "get_agent",
        "get_action_log",
        "get_alerts",
        "get_system_health",
        "get_document",
        "get_damage_graph",
        "get_task_status",
        "get_task_result",
        "quarantine_agent",
        "release_agent",
        "reset_demo_data",
    }
)
AGENT_HINT: Final = "Call list_agents for the current agent ids."
MAX_LISTED_TASKS: Final = 100
STARTUP_TIMEOUT_S: Final = 60.0


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 1)


class SliceBackend(OpsBackend):
    label = "simulation"
    simulated = True
    detail = "four-agent demo slice: scripted W05 agents through the in-process fake gateway"
    simulation_note = (
        "THIS ENDPOINT IS A SIMULATION. Four scripted agents run through an in-process stand-in "
        "for the gateway, and the alerts come from a stand-in document scanner, not the real "
        "monitor. The real gateway, database, monitor and models are not connected."
    )

    def __init__(self, settings: SliceSettings, *, clock: Clock | None = None) -> None:
        self.settings = settings
        self._clock = clock or SystemClock()
        self._log = SliceLog(self._clock)
        self._gateway = RecordingGateway(self._log)
        self._host = SliceHost(self._gateway)
        self._connection: GatewayConnection | None = None
        self._group: TaskGroup | None = None
        self._driver: SliceDriver | None = None
        self._seed: DemoSeed | None = None
        self._generation = 0
        self._loop_scope: anyio.CancelScope | None = None
        self._loop_done: anyio.Event | None = None
        self._reset_lock = anyio.Lock()
        self._damage = DamagePreview()

    def capabilities(self) -> frozenset[str]:
        return CAPABILITIES

    def generation(self) -> int:
        return self._generation

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        async with self._host.running() as connection, anyio.create_task_group() as group:
            self._connection = connection
            self._group = group
            try:
                with anyio.move_on_after(STARTUP_TIMEOUT_S):
                    await self._rebuild(lambda line: None)
                yield
            finally:
                self._group = None
                group.cancel_scope.cancel()

    # World lifecycle.

    async def _stop_loop(self) -> None:
        if self._loop_scope is not None and self._loop_done is not None:
            self._loop_scope.cancel()
            await self._loop_done.wait()
        self._loop_scope = None
        self._loop_done = None

    async def _loop(self, driver: SliceDriver, scope: anyio.CancelScope, done: anyio.Event) -> None:
        cycle = False
        try:
            with scope:
                await driver.run_forever(self.settings.interval_s)
                await anyio.sleep(self.settings.cycle_after_s)
                cycle = True
        finally:
            done.set()
        if cycle and self._group is not None:
            self._group.start_soon(self._cycle)

    async def _cycle(self) -> None:
        """Start the finished workload again from the seed, so the endpoint never goes idle."""
        async with self._reset_lock:
            if self._driver is not None and self._driver.finished:
                logger.info("demo workload finished; restarting it from %s", DEMO_SEED_NAME)
                await self._rebuild(lambda line: None)

    async def _rebuild(self, progress: ProgressFn) -> JsonObject:
        assert self._connection is not None
        progress("Stopping the demo workload.")
        await self._stop_loop()
        progress("Restoring the seeded baseline.")
        seed = build_demo_seed(self.settings)
        self._log = SliceLog(self._clock)
        self._gateway.caller = None
        self._gateway.log = self._log
        self._gateway.seed_workload(seed.workload)
        self._seed = seed
        self._generation += 1
        driver = SliceDriver(
            self._gateway, self._connection, seed.workload.invoice_keys, self._clock
        )
        self._driver = driver
        driver.release_invoices(self.settings.baseline_invoices)
        progress("Running the baseline invoices through the four agents.")
        await driver.run_ready()
        if self.settings.driver and self._group is not None:
            scope, done = anyio.CancelScope(), anyio.Event()
            self._loop_scope, self._loop_done = scope, done
            self._group.start_soon(self._loop, driver, scope, done)
        return {
            "invoices_total": len(driver.invoice_keys),
            "invoices_completed": driver.state.done[AGENT_IDS[-1]],
            "tasks_done": sum(driver.state.done.values()),
            "events": self._log.ledger.head_seq,
            "alerts": len(self._log.alerts),
            "agents": len(AGENT_IDS),
        }

    def _world(self) -> SliceDriver:
        if self._driver is None:
            raise RuntimeError("the demo slice has not started")
        return self._driver

    def _agent(self, agent_id: str) -> str:
        if agent_id not in AGENT_IDS:
            raise not_found("agent", agent_id, AGENT_HINT)
        return agent_id

    def _in_flight(self, driver: SliceDriver, agent_id: str) -> int:
        running = driver.running_task
        busy = running is not None and driver.tasks[running].agent_id == agent_id
        return len(driver.pending(agent_id)) + (1 if busy else 0)

    def _kick(self) -> None:
        if self._loop_scope is None and self._group is not None:
            self._group.start_soon(self._world().run_ready)

    # Observe.

    async def list_agents(self) -> JsonObject:
        driver = self._world()
        agents: list[JsonObject] = []
        for agent_id in AGENT_IDS:
            entry: JsonObject = {
                "ref": f"agent:{agent_id}",
                "role": agent_id,
                "state": "quarantined" if agent_id in driver.state.holds else "running",
                "in_flight_tasks": self._in_flight(driver, agent_id),
                "last_action_seq": self._log.last_seq.get(agent_id, 0),
            }
            if agent_id in driver.state.blocked:
                entry["stalled"] = True
            agents.append(entry)
        return {"agents": agents}

    async def get_agent(self, agent_id: str) -> JsonObject:
        driver = self._world()
        agent_id = self._agent(agent_id)
        hold = driver.state.holds.get(agent_id)
        pending = driver.pending(agent_id)
        holds: list[JsonObject] = []
        if hold is not None:
            holds.append(
                {
                    "kind": "quarantine",
                    "since": hold.since,
                    "since_seq": hold.since_seq,
                    "reason_given": hold.reason_given,
                }
            )
        return {
            "ref": f"agent:{agent_id}",
            "role": agent_id,
            "state": "quarantined" if hold is not None else "running",
            "config_version": f"config:{config_version(agent_id)}",
            "recent": list(reversed(self._log.recent.get(agent_id, []))),
            "holds": holds,
            "in_flight_tasks": self._in_flight(driver, agent_id),
            "pending_tasks": [f"task:{task}" for task in pending[:10]],
            "tasks_done": driver.state.done[agent_id],
            "tasks_failed": driver.state.failed[agent_id],
        }

    async def get_action_log(self, query: ActionLogQuery, window: Window) -> SeqPage:
        if query.incident_id is not None:
            return SeqPage(items=[], has_more=False)
        agent = f"agent:{query.agent_id}" if query.agent_id else None
        task = f"task:{query.task_id}" if query.task_id else None
        entries = [
            (seq, item)
            for seq, item in self._log.actions
            if (agent is None or item["agent"] == agent)
            and (task is None or item["task"] == task)
            and (query.kind is None or item["kind"] == query.kind)
            and (query.since_seq is None or seq > query.since_seq)
        ]
        return slice_newest_first(entries, window)

    async def get_alerts(self, incident_id: str | None, window: Window) -> SeqPage:
        if incident_id is not None:
            return SeqPage(items=[], has_more=False)
        return slice_newest_first(self._log.alerts, window)

    async def get_system_health(self) -> JsonObject:
        driver = self._world()
        ledger = self._log.ledger
        latency = list(self._log.latency_ms)
        quarantined = len(driver.state.holds)
        live = self._loop_scope is not None and not driver.finished
        notes = ["No witness is configured for the demo slice, so the witness reads unreachable."]
        if driver.finished and self.settings.driver:
            notes.append(
                "The demo workload has finished and starts again from the seed within about "
                f"{int(self.settings.cycle_after_s)} seconds; reset_demo_data restarts it now."
            )
        elif driver.finished:
            notes.append("The demo workload has finished; call reset_demo_data to run it again.")
        elif not live:
            notes.append("The continuous workload is off; call reset_demo_data to restart it.")
        return {
            "gateway": {
                "p50_ms": _percentile(latency, 0.50),
                "p95_ms": _percentile(latency, 0.95),
                "events_per_s": ledger.events_per_second(),
            },
            "ledger": {
                "head_seq": ledger.head_seq,
                "head_hash": ledger.head_hash,
                "witness": "unreachable",
            },
            "agents": {
                "running": len(AGENT_IDS) - quarantined,
                "quarantined": quarantined,
                "frozen": 0,
            },
            "incidents_open": 0,
            "demo_driver": "running" if live else "paused",
            "backend": self.label,
            "backend_detail": self.detail,
            "workload": {
                "seed": DEMO_SEED_NAME,
                "invoices_total": len(driver.invoice_keys),
                "invoices_released": driver.state.released,
                "invoices_completed": driver.state.done[AGENT_IDS[-1]],
                "tasks_failed": sum(driver.state.failed.values()),
            },
            "notes": notes,
        }

    async def get_document(self, doc_id: str) -> StoredDocument:
        documents = self._seed.documents if self._seed is not None else {}
        stored = documents.get(doc_id)
        if stored is None:
            raise not_found(
                "document",
                f"document:{doc_id}",
                "Document ids appear in the reads of get_action_log.",
            )
        return stored

    async def get_task_status(self, task_id: str) -> JsonObject:
        driver = self._world()
        record = driver.tasks.get(task_id)
        if record is not None:
            status: JsonObject = {
                "task_id": f"task:{task_id}",
                "agent": f"agent:{record.agent_id}",
                "status": record.status,
                "invoice_key": safe(record.invoice_key),
                "started_at": record.started_at,
                "finished_at": record.finished_at,
            }
            if record.error is not None:
                status["error"] = record.error
            return status
        agent_id = driver.queued_task(task_id)
        if agent_id is None:
            raise not_found(
                "task",
                f"task:{task_id}",
                "Task ids appear in get_action_log; tasks for invoices not released yet do not "
                "exist yet.",
            )
        held = agent_id in driver.state.holds
        return {
            "task_id": f"task:{task_id}",
            "agent": f"agent:{agent_id}",
            "status": "queued",
            "waiting_for": "the agent's release from quarantine" if held else "its turn",
        }

    async def get_damage_graph(self, incident_id: str | None, roots: tuple[str, ...]) -> JsonObject:
        if incident_id is not None:
            raise not_found(
                "incident",
                incident_id,
                "The demo slice records no incidents yet; give roots instead, for example "
                "'agent:payments' or a version from get_action_log.",
            )
        resolved: list[str] = []
        for root in roots:
            if root.startswith("agent:"):
                agent_id = self._agent(root.split(":", 1)[1])
                resolved.append(f"config:{config_version(agent_id)}")
            else:
                resolved.append(root)
        log, gateway = self._log, self._gateway
        facts = SliceFacts(
            generation=self._generation,
            head_seq=log.ledger.head_seq,
            known_refs=frozenset(log.known_refs),
            seeded_versions=dict(log.seeded_versions),
            live_versions=frozenset(gateway.live_versions().values()),
        )
        try:
            graph = await anyio.to_thread.run_sync(
                self._damage.graph,
                list(dict.fromkeys(resolved)),
                facts,
                log.ledger.closure_events,
            )
        except UnknownRootError as error:
            raise invalid_input(
                f"The ledger has no object {quote_id(error.root)} to start from. Use refs that "
                "appear in get_action_log, or 'agent:<id>' from list_agents."
            ) from None
        graph["roots"] = list(roots)
        return graph

    async def get_task_result(self, task_id: str) -> JsonObject:
        status = await self.get_task_status(task_id)
        record = self._world().tasks.get(task_id)
        result: JsonObject = {
            "task_id": status["task_id"],
            "status": status["status"],
            "outputs": record.outputs if record is not None else None,
            "incident_ids": [],
        }
        if record is None or record.status == "running":
            result["note"] = "The task has not finished yet; check get_task_status."
        elif record.error is not None:
            result["error"] = record.error
        return result

    # Kill Switch.

    async def quarantine_agent(self, agent_id: str, reason: str | None) -> JsonObject:
        driver = self._world()
        agent_id = self._agent(agent_id)
        newly = driver.quarantine(
            agent_id, since_seq=self._log.ledger.head_seq, reason_given=reason is not None
        )
        paused = driver.pending(agent_id)
        result: JsonObject = {
            "ref": f"agent:{agent_id}",
            "state": "quarantined",
            "paused_tasks": [f"task:{task}" for task in paused[:MAX_LISTED_TASKS]],
            "paused_total": len(paused),
        }
        running = driver.running_task
        if running is not None and driver.tasks[running].agent_id == agent_id:
            result["finishing_task"] = f"task:{running}"
            result["note"] = "The task already running finishes its last steps; no new task starts."
        if not newly:
            result["note"] = "The agent was already quarantined; nothing changed."
        return result

    async def release_agent(self, agent_id: str) -> JsonObject:
        driver = self._world()
        agent_id = self._agent(agent_id)
        released = driver.release(agent_id)
        resumed = driver.pending(agent_id)
        result: JsonObject = {
            "ref": f"agent:{agent_id}",
            "state": "running",
            "resumed_tasks": [f"task:{task}" for task in resumed[:MAX_LISTED_TASKS]],
            "resumed_total": len(resumed),
        }
        if released:
            self._kick()
        else:
            result["note"] = "The agent was not quarantined; nothing changed."
        return result

    async def reset_demo_data(self) -> JobWork:
        async def work(progress: ProgressFn) -> JsonObject:
            async with self._reset_lock:
                counts = await self._rebuild(progress)
            return {"status": "ready", "seed": DEMO_SEED_NAME, "baseline_counts": counts}

        return work
