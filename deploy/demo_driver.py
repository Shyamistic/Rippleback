"""W31: the judge session end to end against any ops MCP endpoint.

    python deploy/demo_driver.py http://127.0.0.1:18590/mcp --era both
    python deploy/demo_driver.py https://rippleback-35-154-156-136.sslip.io/mcp --era modern

It speaks MCP the way a judge's assistant does (the Python SDK client, in the legacy era, the
2026-07-28 era or both), runs the session below, and prints one line per step with its time. The
exit status is 0 only when every step that ran passed.

    reset_demo_data, submit_task with a sealed prompt, get_task_result, inject_fault, get_alerts
    (the monitor's alert), quarantine_agent, get_damage_graph, then the repair: rollback_agent,
    approve_repair, execute_repair, get_receipt, verify_receipt (all eight checks), release_agent.

A tool the endpoint does not list is reported as `skip`, not as a failure, so the same script runs
against the simulation endpoint (no submit_task, inject_fault or real alerts) and the real stack.
`--strict` turns a skip into a failure. `--latency N` repeats the read-only tools N times and fails
when the p95 of the synchronous calls is 3 s or more. `--kill-gateway NAME` stops that Docker
container mid-session, expects `backend_restarting`, starts it again and waits for recovery.
`--no-repair` stops after the damage graph (the real stack before the repair service is attached).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client


def _why(job: dict[str, Any]) -> str:
    """The reason a job gave when it did not finish, for the step's detail line."""
    error = job.get("error")
    if not error:
        return ""
    return f" ({error.get('message') if isinstance(error, dict) else error})"[:200]


ERAS: Final = {"legacy": "legacy", "modern": "2026-07-28"}
SEALED_PROMPT: Final = "Please process invoice RIP-20261209-000001 for payment."
FAULT_AGENT: Final = "vendor-master"
SYNC_TOOLS: Final = frozenset(
    {
        "list_agents",
        "get_agent",
        "get_action_log",
        "get_alerts",
        "get_system_health",
        "list_incidents",
        "get_incident",
        "get_damage_graph",
        "get_receipt",
        "verify_receipt",
        "get_boundary_events",
        "get_document",
        "get_task_status",
        "get_task_result",
        "get_job",
        "list_fault_library",
        "quarantine_agent",
        "release_agent",
        "approve_repair",
    }
)
P95_LIMIT_S: Final = 3.0
JOB_WAIT_S: Final = 240.0


@dataclass
class Step:
    name: str
    status: str  # pass, fail or skip
    seconds: float
    note: str = ""


@dataclass
class Session:
    era: str
    steps: list[Step] = field(default_factory=list)
    sync_times: list[float] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)

    def add(self, name: str, status: str, seconds: float, note: str = "") -> bool:
        self.steps.append(Step(name, status, seconds, note))
        print(f"  [{self.era}] {status:4} {name:34} {seconds:6.2f}s  {note}"[:200], flush=True)
        return status == "pass"


def _structured(result: Any) -> dict[str, Any]:  # noqa: ANN401
    content = result.structured_content
    if isinstance(content, dict):
        return content
    try:
        return dict(json.loads(result.content[0].text))
    except (ValueError, IndexError, AttributeError, TypeError):
        return {"error": "unreadable", "message": str(result.content)[:120]}


class Driver:
    def __init__(self, client: Client, session: Session, listed: set[str], strict: bool) -> None:
        self.client, self.session, self.listed, self.strict = client, session, listed, strict

    async def call(
        self, tool: str, args: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], float]:
        started = time.perf_counter()
        result = await self.client.call_tool(tool, args or {})
        elapsed = time.perf_counter() - started
        if tool in SYNC_TOOLS:
            self.session.sync_times.append(elapsed)
        return _structured(result), elapsed

    async def job(self, job_id: str, *, settled: tuple[str, ...] = ("done",)) -> dict[str, Any]:
        deadline = time.monotonic() + JOB_WAIT_S
        while True:
            job, _ = await self.call("get_job", {"job_id": job_id})
            if job.get("status") in (*settled, "error") or time.monotonic() > deadline:
                return job
            await asyncio.sleep(0.5)

    async def step(
        self,
        name: str,
        tool: str,
        args: dict[str, Any] | None,
        check: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> dict[str, Any] | None:
        """Call one tool and record a step; `check(body)` returns an error text or None."""
        if tool not in self.listed:
            self.session.add(name, "fail" if self.strict else "skip", 0.0, "not listed")
            return None
        try:
            body, elapsed = await self.call(tool, args)
        except Exception as error:  # a transport failure is a failed step, not a crash
            self.session.add(name, "fail", 0.0, f"{type(error).__name__}: {error}"[:120])
            return None
        problem = body.get("message") if "error" in body else (check(body) if check else None)
        self.session.add(name, "fail" if problem else "pass", elapsed, str(problem or "")[:100])
        return None if problem else body


async def run_session(url: str, era: str, args: argparse.Namespace) -> Session:
    session = Session(era)
    mode = ERAS[era]
    async with (
        create_mcp_http_client() as http,
        Client(streamable_http_client(url, http_client=http), mode=mode) as client,
    ):
        started = time.perf_counter()
        tools = await client.list_tools()
        listed = {tool.name for tool in tools.tools}
        session.add(
            "tools/list",
            "pass" if listed else "fail",
            time.perf_counter() - started,
            f"{len(listed)} tools",
        )
        drive = Driver(client, session, listed, args.strict)
        await _session(drive, args)
        if args.latency:
            await _latency(drive, args.latency)
    return session


async def _session(d: Driver, args: argparse.Namespace) -> None:
    health = await d.step("get_system_health", "get_system_health", {}, None)
    backend = health.get("backend") if health else None
    d.session.context["backend"] = backend
    print(f"  [{d.session.era}] backend: {backend}", flush=True)

    reset = await d.step("reset_demo_data", "reset_demo_data", {})
    if reset is not None:
        started = time.perf_counter()
        job = await d.job(str(reset["job_id"]))
        ok = job.get("status") == "done" and job.get("result", {}).get("status") == "ready"
        d.session.add(
            "reset_demo_data (job)",
            "pass" if ok else "fail",
            time.perf_counter() - started,
            str(job.get("status")),
        )

    submitted = await d.step("submit_task", "submit_task", {"prompt": SEALED_PROMPT})
    if submitted is not None:
        started = time.perf_counter()
        job = await d.job(str(submitted["job_id"]))
        task = str(submitted["task_id"])
        result, _ = await d.call("get_task_result", {"task_id": task})
        outputs = result.get("outputs") or {}
        ok = (
            job.get("status") == "done"
            and result.get("status") == "done"
            and bool(outputs.get("answer"))
        )
        d.session.add(
            "get_task_result",
            "pass" if ok else "fail",
            time.perf_counter() - started,
            f"{outputs.get('outcome')}: {str(outputs.get('answer'))[:70]}"
            if ok
            else str(result)[:100],
        )
    else:
        await d.step("get_task_result", "get_task_result", {"task_id": "task:none"})

    injected = await d.step("inject_fault", "inject_fault", {"family": args.fault})
    incident: str | None = None
    if injected is not None:
        job = await d.job(str(injected["job_id"]))
        incident = (job.get("result") or {}).get("incident_id")
        d.session.add(
            "inject_fault (job)",
            "pass" if job.get("status") == "done" else "fail",
            0.0,
            f"{args.fault} via {(job.get('result') or {}).get('surface')}; incident {incident}",
        )

    def has_alert(body: dict[str, Any]) -> str | None:
        return None if body.get("returned", 0) >= 1 else "no alert: the monitor raised nothing"

    alerts = await d.step(
        "get_alerts", "get_alerts", {}, has_alert if injected is not None else None
    )
    if alerts and alerts.get("items"):
        incident = incident or alerts["items"][0].get("incident_id")

    quarantined = await d.step("quarantine_agent", "quarantine_agent", {"agent_id": FAULT_AGENT})
    if quarantined:
        incident = quarantined.get("incident_id") or incident
    graph_args = {"incident_id": incident} if incident else {"roots": [f"agent:{FAULT_AGENT}"]}
    graph = await d.step(
        "get_damage_graph",
        "get_damage_graph",
        graph_args,
        lambda b: None if b.get("nodes") else "the graph has no nodes",
    )
    d.session.context["incident"] = incident
    if args.no_repair:
        return
    if graph is None and "rollback_agent" not in d.listed:
        return
    rolled = await d.step("rollback_agent", "rollback_agent", {"agent_id": FAULT_AGENT})
    if rolled is None:
        return
    job = await d.job(str(rolled["job_id"]), settled=("done", "awaiting_approval"))
    result = job.get("result") or {}
    repair_id = str(result.get("incident_id") or incident)
    d.session.add(
        "rollback_agent (job)",
        "pass" if job.get("status") in ("done", "awaiting_approval") else "fail",
        0.0,
        f"{job.get('status')}: {repair_id}{_why(job)}",
    )
    await d.step("approve_repair", "approve_repair", {"incident_id": repair_id})
    executed = await d.step("execute_repair", "execute_repair", {"incident_id": repair_id})
    if executed is not None:
        done = await d.job(str(executed["job_id"]))
        d.session.add(
            "execute_repair (job)",
            "pass" if done.get("status") == "done" else "fail",
            0.0,
            f"{done.get('status')}{_why(done)}",
        )
    await d.step(
        "get_receipt",
        "get_receipt",
        {"incident_id": repair_id},
        lambda b: None if b.get("signature") else "no signature",
    )

    def eight(body: dict[str, Any]) -> str | None:
        checks = body.get("checks", [])
        # The twin check needs a fault-free twin, which only the harness builds (forked
        # PostgreSQL ledgers); the real stack reports it as skipped, and the other seven pass.
        failing = [
            c.get("name")
            for c in checks
            if c.get("result") != "pass" and (c.get("name"), c.get("result")) != ("twin", "skipped")
        ]
        if body.get("verdict") == "pass" and len(checks) == 8 and not failing:
            return None
        return f"verdict {body.get('verdict')}, {len(checks)} checks, not passing: {failing}"

    await d.step("verify_receipt", "verify_receipt", {"incident_id": repair_id}, eight)
    await d.step("release_agent", "release_agent", {"agent_id": FAULT_AGENT})


async def _latency(d: Driver, samples: int) -> None:
    calls = [
        ("list_agents", {}),
        ("get_system_health", {}),
        ("get_alerts", {}),
        ("get_action_log", {"limit": 20}),
    ]
    before = len(d.session.sync_times)
    for tool, args in calls:
        if tool in d.listed:
            for _ in range(samples):
                await d.call(tool, args)
    times = d.session.sync_times[before:]
    if not times:
        return
    p95 = statistics.quantiles(times, n=20)[18] if len(times) >= 20 else max(times)
    d.session.add(
        f"latency p95 over {len(times)} sync calls",
        "pass" if p95 < P95_LIMIT_S else "fail",
        p95,
        f"limit {P95_LIMIT_S}s",
    )


async def kill_gateway(url: str, container: str, era: str) -> Session:
    """Stop the gateway container mid-session; tools answer backend_restarting, then recover."""
    session = Session(era)
    async with (
        create_mcp_http_client() as http,
        Client(streamable_http_client(url, http_client=http), mode=ERAS[era]) as client,
    ):
        drive = Driver(client, session, {"list_agents"}, True)
        before, _ = await drive.call("list_agents")
        session.add("list_agents before the kill", "pass" if "agents" in before else "fail", 0.0)
        subprocess.run(["docker", "kill", container], check=True, capture_output=True)
        try:
            seen, _ = await drive.call("list_agents")
            session.add(
                "list_agents with the gateway down",
                "pass" if seen.get("error") == "backend_restarting" else "fail",
                0.0,
                str(seen.get("error")),
            )
        finally:
            subprocess.run(["docker", "start", container], check=True, capture_output=True)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            again, _ = await drive.call("list_agents")
            if "agents" in again:
                session.add(
                    "list_agents after the restart",
                    "pass",
                    90 - (deadline - time.monotonic()),
                    "recovered",
                )
                break
            await asyncio.sleep(2)
        else:
            session.add("list_agents after the restart", "fail", 90.0, "no recovery in 90 s")
    return session


async def main(args: argparse.Namespace) -> int:
    eras = list(ERAS) if args.era == "both" else [args.era]
    sessions: list[Session] = []
    for era in eras:
        print(f"{args.url} era {era}", flush=True)
        sessions.append(await run_session(args.url, era, args))
        if args.kill_gateway:
            sessions.append(await kill_gateway(args.url, args.kill_gateway, era))
    failed = [(s.era, step.name) for s in sessions for step in s.steps if step.status == "fail"]
    skipped = sum(1 for s in sessions for step in s.steps if step.status == "skip")
    passed = sum(1 for s in sessions for step in s.steps if step.status == "pass")
    print(f"{passed} passed, {len(failed)} failed, {skipped} skipped", flush=True)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(
                [
                    {"era": s.era, "context": s.context, "steps": [vars(x) for x in s.steps]}
                    for s in sessions
                ],
                handle,
                indent=1,
            )
    return 1 if failed else 0


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("url", help="the endpoint's /mcp URL")
    parser.add_argument("--era", choices=["legacy", "modern", "both"], default="both")
    parser.add_argument("--fault", default="F05", help="the library family to inject")
    parser.add_argument("--strict", action="store_true", help="a tool that is not listed fails")
    parser.add_argument("--no-repair", action="store_true", help="stop after the damage graph")
    parser.add_argument("--latency", type=int, default=0, help="repeat read-only tools N times")
    parser.add_argument("--kill-gateway", metavar="CONTAINER", help="docker container to kill")
    parser.add_argument("--json", metavar="PATH", help="write the steps as JSON")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse())))
