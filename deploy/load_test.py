"""Load test and soak for the public MCP endpoint, with judge-style sessions (R11).

    python deploy/load_test.py URL --sessions 3 --out docs/evidence/load-3.json
    python deploy/load_test.py URL --soak-minutes 120 --every-minutes 5 --out soak.json

Burst: N sessions run at once, each a full judge session in the 2026-07-28 era or the legacy era
(alternating): a non-finance task, a finance task, a fault (a different family per session), the
alert, quarantine, damage graph, rollback, approve, execute, receipt, verify and release. Soak: one
full session every `--every-minutes` for `--soak-minutes`, alternating the eras. Every tool call is
timed. The report gives p50, p95 and max per tool, the errors with their text, each session's steps
and, for the soak, the verify and rollback time of every round so that drift shows. VM memory is
sampled separately by deploy/prod/aws/vm_sample.ps1 while this runs. Nothing is tuned: a failure is
reported as it happened. The sessions do not reset the world.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import UTC, datetime
from typing import Any

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

FAMILIES = ["F05", "F01", "F02"]
FALLBACK_AGENT = {"F05": "vendor-master", "F01": "inbox", "F02": "approver"}
ERAS = ["2026-07-28", "legacy"]
NON_FINANCE = "Write a two-line note welcoming a new colleague and save it as a document."
FINANCE = "Please process invoice RIP-20261209-000001 for payment."
JOB_WAIT_S = 240.0


def structured(result: Any) -> dict[str, Any]:  # noqa: ANN401
    content = result.structured_content
    if isinstance(content, dict):
        return content
    try:
        return dict(json.loads(result.content[0].text))
    except (ValueError, IndexError, AttributeError, TypeError):
        return {"error": "unreadable"}


class Judge:
    def __init__(self, client: Client, label: str, calls: list[dict[str, Any]]) -> None:
        self.client, self.label, self.calls = client, label, calls
        self.steps: list[dict[str, Any]] = []

    async def call(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            body = structured(await self.client.call_tool(tool, args or {}))
            error = body.get("message") if "error" in body else None
        except Exception as exc:  # a transport failure is a result
            body, error = {}, f"{type(exc).__name__}: {exc}"[:200]
        self.calls.append(
            {
                "session": self.label,
                "tool": tool,
                "seconds": round(time.perf_counter() - started, 3),
                "error": error,
                "at": datetime.now(UTC).isoformat(),
            }
        )
        return {"_error": error, **body} if error else body

    async def job(self, job_id: str, settled: tuple[str, ...] = ("done",)) -> dict[str, Any]:
        deadline = time.monotonic() + JOB_WAIT_S
        while True:
            job = await self.call("get_job", {"job_id": job_id})
            if job.get("status") in (*settled, "error") or job.get("_error"):
                return job
            if time.monotonic() > deadline:
                return {**job, "_error": "job wait timed out"}
            await asyncio.sleep(1.0)

    def step(self, name: str, ok: bool, seconds: float, note: str = "") -> bool:
        self.steps.append(
            {"step": name, "ok": ok, "seconds": round(seconds, 2), "note": note[:200]}
        )
        return ok


async def judge_session(
    url: str, era: str, family: str, label: str, calls: list[dict[str, Any]]
) -> dict[str, Any]:
    started = time.monotonic()
    out: dict[str, Any] = {"session": label, "era": era, "family": family}
    try:
        async with (
            create_mcp_http_client(headers={"X-Rippleback-Session": f"load-{label}"}) as http,
            Client(streamable_http_client(url, http_client=http), mode=era) as client,
        ):
            j = Judge(client, label, calls)
            await _flow(j, family)
            out["steps"] = j.steps
    except Exception as exc:
        out["steps"] = []
        out["crash"] = f"{type(exc).__name__}: {exc}"[:300]
    out["seconds"] = round(time.monotonic() - started, 1)
    out["ok"] = bool(out["steps"]) and all(s["ok"] for s in out["steps"]) and "crash" not in out
    return out


async def _flow(j: Judge, family: str) -> None:
    for name, prompt in (
        ("submit non-finance task", NON_FINANCE),
        ("submit finance task", FINANCE),
    ):
        began = time.monotonic()
        sub = await j.call("submit_task", {"prompt": prompt})
        if sub.get("_error"):
            j.step(name, False, time.monotonic() - began, str(sub["_error"]))
            continue
        done = await j.job(str(sub["job_id"]))
        res = await j.call("get_task_result", {"task_id": sub["task_id"]})
        outcome = (res.get("outputs") or {}).get("outcome")
        j.step(
            name,
            not done.get("_error") and outcome in ("done", "cannot_do"),
            time.monotonic() - began,
            f"outcome {outcome}",
        )
    began = time.monotonic()
    inj = await j.call("inject_fault", {"family": family})
    incident = None
    if inj.get("job_id"):
        job = await j.job(str(inj["job_id"]))
        incident = (job.get("result") or {}).get("incident_id")
        j.step(
            "inject fault",
            job.get("status") == "done",
            time.monotonic() - began,
            f"{family} incident {incident}",
        )
    else:
        j.step("inject fault", False, time.monotonic() - began, str(inj.get("_error", inj))[:150])
    began = time.monotonic()
    alerts = await j.call("get_alerts", {})
    items = alerts.get("items") or []
    j.step("alert raised", bool(items), time.monotonic() - began, f"{len(items)} alerts")
    agent = FALLBACK_AGENT[family]
    for item in items:
        named = str(item.get("agent_id") or item.get("agent") or "").replace("agent:", "")
        if named and named != "orchestrator":
            agent = named
            break
    began = time.monotonic()
    quarantined = await j.call("quarantine_agent", {"agent_id": agent})
    j.step(
        "quarantine",
        not quarantined.get("_error"),
        time.monotonic() - began,
        str(quarantined.get("_error", agent)),
    )
    incident = quarantined.get("incident_id") or incident
    graph = await j.call(
        "get_damage_graph", {"incident_id": incident} if incident else {"roots": [f"agent:{agent}"]}
    )
    j.step("damage graph", bool(graph.get("nodes")), 0.0, str(graph.get("_error", ""))[:100])
    began = time.monotonic()
    rolled = await j.call("rollback_agent", {"agent_id": agent})
    if rolled.get("_error") or not rolled.get("job_id"):
        j.step("rollback", False, time.monotonic() - began, str(rolled.get("_error", rolled))[:150])
        await j.call("release_agent", {"agent_id": agent})
        return
    job = await j.job(str(rolled["job_id"]), settled=("done", "awaiting_approval"))
    repair = str((job.get("result") or {}).get("incident_id") or incident)
    j.step(
        "rollback",
        job.get("status") in ("done", "awaiting_approval"),
        time.monotonic() - began,
        f"{job.get('status')} {repair} {job.get('_error', '')}",
    )
    began = time.monotonic()
    approved = await j.call("approve_repair", {"incident_id": repair})
    executed = await j.call("execute_repair", {"incident_id": repair})
    done = await j.job(str(executed["job_id"])) if executed.get("job_id") else executed
    j.step(
        "approve and execute",
        not approved.get("_error") and done.get("status") == "done",
        time.monotonic() - began,
        f"{done.get('status')} {done.get('_error', '')}",
    )
    receipt = await j.call("get_receipt", {"incident_id": repair})
    j.step("receipt", bool(receipt.get("signature")), 0.0, str(receipt.get("_error", ""))[:100])
    began = time.monotonic()
    verdict = await j.call("verify_receipt", {"incident_id": repair})
    checks = verdict.get("checks") or []
    bad = [c.get("name") for c in checks if c.get("result") not in ("pass", "skipped")]
    j.step(
        "verify receipt",
        verdict.get("verdict") == "pass" and not bad,
        time.monotonic() - began,
        f"{verdict.get('verdict')} {bad} {verdict.get('_error', '')}",
    )
    await j.call("release_agent", {"agent_id": agent})


def table(calls: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for tool in sorted({c["tool"] for c in calls}):
        sample = [c["seconds"] for c in calls if c["tool"] == tool]
        errors = [c["error"] for c in calls if c["tool"] == tool and c["error"]]
        p95 = statistics.quantiles(sample, n=20)[18] if len(sample) >= 20 else max(sample)
        out[tool] = {
            "calls": len(sample),
            "p50_s": round(statistics.median(sample), 3),
            "p95_s": round(p95, 3),
            "max_s": round(max(sample), 3),
            "errors": len(errors),
            "error_texts": sorted(set(errors))[:5],
        }
    return out


async def burst(url: str, sessions: int) -> dict[str, Any]:
    calls: list[dict[str, Any]] = []
    began = time.monotonic()
    results = await asyncio.gather(
        *(
            judge_session(url, ERAS[i % 2], FAMILIES[i % 3], f"s{i + 1}", calls)
            for i in range(sessions)
        )
    )
    return {
        "mode": "burst",
        "sessions": results,
        "wall_seconds": round(time.monotonic() - began, 1),
        "per_tool": table(calls),
        "calls": len(calls),
    }


async def soak(url: str, minutes: float, every: float) -> dict[str, Any]:
    calls: list[dict[str, Any]] = []
    rounds: list[dict[str, Any]] = []
    began = time.monotonic()
    number = 0
    while time.monotonic() - began < minutes * 60:
        number += 1
        slot = time.monotonic()
        before = len(calls)
        result = await judge_session(
            url, ERAS[number % 2], FAMILIES[number % 3], f"r{number}", calls
        )
        mine = calls[before:]
        rounds.append(
            {
                "round": number,
                "at": datetime.now(UTC).isoformat(),
                "ok": result["ok"],
                "session_seconds": result["seconds"],
                "verify_s": next(
                    (c["seconds"] for c in mine if c["tool"] == "verify_receipt"), None
                ),
                "rollback_job_s": next(
                    (s["seconds"] for s in result.get("steps", []) if s["step"] == "rollback"), None
                ),
                "p95_read_s": _p95(
                    [
                        c["seconds"]
                        for c in mine
                        if c["tool"] in ("get_alerts", "get_system_health", "list_agents")
                    ]
                ),
                "failed_steps": [s["step"] for s in result.get("steps", []) if not s["ok"]],
                "crash": result.get("crash"),
            }
        )
        print(json.dumps(rounds[-1]), flush=True)
        await asyncio.sleep(max(0.0, every * 60 - (time.monotonic() - slot)))
    return {
        "mode": "soak",
        "minutes": minutes,
        "every_minutes": every,
        "rounds": rounds,
        "per_tool": table(calls),
        "calls": len(calls),
    }


def _p95(sample: list[float]) -> float | None:
    if not sample:
        return None
    return round(statistics.quantiles(sample, n=20)[18] if len(sample) >= 20 else max(sample), 3)


async def main(args: argparse.Namespace) -> int:
    started = datetime.now(UTC).isoformat()
    report = (
        await soak(args.url, args.soak_minutes, args.every_minutes)
        if args.soak_minutes
        else await burst(args.url, args.sessions)
    )
    report = {
        "url": args.url,
        "started_utc": started,
        "ended_utc": datetime.now(UTC).isoformat(),
        **report,
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    ok = [s["ok"] for s in report.get("sessions", [])] or [
        r["ok"] for r in report.get("rounds", [])
    ]
    print(
        json.dumps(
            {
                "ok": f"{sum(ok)}/{len(ok)}",
                "per_tool_p95": {k: v["p95_s"] for k, v in report["per_tool"].items()},
            },
            indent=1,
        )
    )
    return 0 if all(ok) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--sessions", type=int, default=3)
    parser.add_argument("--soak-minutes", type=float, default=0)
    parser.add_argument("--every-minutes", type=float, default=5)
    parser.add_argument("--out", required=True)
    sys.exit(asyncio.run(main(parser.parse_args())))
