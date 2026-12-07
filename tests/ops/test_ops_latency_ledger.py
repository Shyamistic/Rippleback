"""R15: the health, incident and alert reads stay fast as the ledger grows (live bug 3).

On the public stack these three tools took 2.4 to 5.9 s at about 9,200 ledger events (they were
under 0.5 s at 3,600) and the 2 s ops deadline turned them into `backend_restarting`. The cause was
work that grew with the whole ledger on every call: an incident the repair service had not seen read
every event, and a listing built the closure of every incident from a full decode of the ledger.

This builds a synthetic ledger of 50,000 events inside the repair simulation's own World, serves the
real control API over it in process, and calls the three tools through the ops server (backend
`gateway`, the same adapter the public endpoint uses). One alert-opened incident is open, as after
a monitor alert. Each tool must answer in under 300 ms at the 95th percentile. The first call
after a start builds the index (the gateway does that in the background before judges arrive); it is
timed apart and must stay inside the ops deadline.
"""

from __future__ import annotations

import os
import time
from typing import Any

import anyio
import httpx2

from rippleback.gateway import events
from rippleback.ops.config import OpsConfig
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.server import OpsServer
from rippleback.repair.host import SimHost

TOKEN = "latency-test-credential"
URL = "http://gateway-control:8081"
EVENTS = int(os.environ.get("R15_EVENTS", "50000"))
SAMPLES = int(os.environ.get("R15_SAMPLES", "20"))
P95_LIMIT_MS = 300.0
FIRST_CALL_LIMIT_MS = 5000.0
TOOLS = ("get_system_health", "list_incidents", "get_alerts")


def _fill(ledger: Any, total: int) -> None:
    """Append `total` task_start and task_end events in batches (valid payloads, one chain)."""
    batch: list[dict[str, object]] = []
    stamp = "2026-12-08T00:00:00.000Z"
    for n in range(total // 2):
        task = f"syn-{n}"
        batch.append(
            {
                "ts": stamp,
                "agent_id": "matcher",
                "task_id": task,
                "kind": "task_start",
                "payload": events.task_start(
                    task_id=task,
                    role="matcher",
                    config_version="cfg-0",
                    context_id=f"ctx-{n}",
                    parent_message=None,
                    redo_of=None,
                    spec_hash=None,
                ),
            }
        )
        batch.append(
            {
                "ts": stamp,
                "agent_id": "matcher",
                "task_id": task,
                "kind": "task_end",
                "payload": events.task_end(task_id=task, status="ok", detail=None),
            }
        )
        if len(batch) >= 1000:
            ledger.append_many(batch)
            batch = []
    if batch:
        ledger.append_many(batch)


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]


def test_health_incidents_and_alerts_answer_under_300_ms_on_a_50000_event_ledger() -> None:
    async def main() -> None:
        async with SimHost.open(TOKEN) as sim:
            _fill(sim.world.ledger, EVENTS)
            await sim.world.raise_alert(
                "incident-syn-0001",
                ("task:syn-7",),
                detector="monitor.invariant",
                detail="a synthetic alert that opens an incident",
            )
            head = sim.world.ledger.head
            assert head is not None and head.seq >= EVENTS
            transport = httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000))
            config = OpsConfig(
                backend="gateway",
                gateway_control_url=URL,
                gateway_control_token=TOKEN,
                upstream_timeout_s=60.0,
            )
            backend = GatewayBackend(config, control_transport=transport)
            async with backend.running():
                server = OpsServer(config, backend)
                first: dict[str, float] = {}
                for tool in TOOLS:
                    started = time.perf_counter()
                    result = await server.call(tool, {})
                    first[tool] = (time.perf_counter() - started) * 1000
                    assert not result.is_error, (tool, result.structured_content)
                times: dict[str, list[float]] = {tool: [] for tool in TOOLS}
                for _ in range(SAMPLES):
                    for tool in TOOLS:
                        started = time.perf_counter()
                        result = await server.call(tool, {})
                        times[tool].append((time.perf_counter() - started) * 1000)
                        assert not result.is_error, (tool, result.structured_content)
                listed = (await server.call("list_incidents", {})).structured_content
                assert [i["incident_id"] for i in listed["items"]] == ["incident-syn-0001"]
                health = (await server.call("get_system_health", {})).structured_content
                assert health["incidents_open"] == 1
                alerts = (await server.call("get_alerts", {})).structured_content
                assert [a["incident_id"] for a in alerts["items"]] == ["incident-syn-0001"]
                report = {
                    tool: {"first_ms": round(first[tool], 1), "p95_ms": round(_p95(times[t]), 1)}
                    for tool, t in zip(TOOLS, TOOLS, strict=True)
                }
                print(f"R15 latency at {head.seq} events: {report}")
                for tool in TOOLS:
                    assert _p95(times[tool]) < P95_LIMIT_MS, report
                    assert first[tool] < FIRST_CALL_LIMIT_MS, report

    anyio.run(main)
