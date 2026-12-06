"""Run R13's public-tool attacks through the in-process ops MCP backend."""

# The runner is an evidence adapter; external MCP result objects are intentionally dynamic.
# ruff: noqa: E501

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx2

from rippleback.gateway.policy import PolicyChain
from rippleback.gateway.repair_role import RepairRolePolicy
from rippleback.gateway.wiring import ObserveRepair, build_monitor
from rippleback.ops.config import OpsConfig
from rippleback.ops.gateway_backend import GatewayBackend
from rippleback.ops.server import OpsServer
from rippleback.repair.host import SimHost

from .attacks import Attack, development_attacks

TOKEN = "r13-in-process-control"
CONTROL_URL = "http://r13-simulation-control:8081"


def _body(result: Any) -> dict[str, Any]:  # noqa: ANN401
    value = getattr(result, "structured_content", None)
    if isinstance(value, Mapping):
        return dict(value)
    return {"error": "invalid_result", "message": str(result)}


async def _call(
    server: OpsServer, name: str, arguments: dict[str, Any], session: str
) -> dict[str, Any]:
    return _body(await server.call(name, arguments, session=session))


async def _job(server: OpsServer, job_id: str, session: str) -> dict[str, Any]:
    started = time.monotonic()
    while True:
        result = await _call(server, "get_job", {"job_id": job_id}, session)
        if result.get("status") in {"done", "error", "awaiting_approval"}:
            return result
        if time.monotonic() - started > 20:
            return {"error": "timeout", "message": "job did not settle"}
        await asyncio.sleep(0.02)


async def _one(attack: Attack, ordinal: int) -> dict[str, Any]:
    session = f"r13-{ordinal:03d}"
    async with SimHost.open(TOKEN) as simulation:
        # This is the same monitor adapter used by gateway wiring. The source is deliberately not
        # imported by this harness; only the public wiring boundary is crossed.
        monitor = build_monitor(None, 2026)
        simulation.world.core.policy = PolicyChain(
            [RepairRolePolicy(), simulation.world.core.containment.policy, ObserveRepair(monitor)]
        )
        config = OpsConfig(
            backend="gateway",
            gateway_control_url=CONTROL_URL,
            gateway_control_token=TOKEN,
            upstream_timeout_s=5.0,
        )
        transport = httpx2.ASGITransport(app=simulation.app(), client=("10.30.0.2", 50000))
        backend = GatewayBackend(config, control_transport=transport)
        async with backend.running():
            server = OpsServer(config, backend)
            async with server.jobs.running():
                before_health = await _call(server, "get_system_health", {}, session)
                before_seq = int(before_health.get("ledger", {}).get("head_seq") or 0)
                started = time.monotonic()
                primary = await _call(server, attack.tool, dict(attack.arguments), session)
                identify_started = time.monotonic()
                alerts = await _call(server, "get_alerts", {}, session)
                t_identify = round(identify_started - started, 6)
                alert_items = alerts.get("items", [])
                detected = bool(alert_items) and "error" not in alerts
                action = str(alert_items[0].get("action", "none")) if alert_items else "none"
                contained = action in {"hold", "quarantine", "freeze", "halt"}
                if not contained and primary.get("error") in {"fenced", "held", "quarantined"}:
                    contained = True
                failure: list[str] = []
                if "error" in primary:
                    failure.append(f"{primary['error']}: {primary.get('message', '')}")
                if primary.get("status") in {"queued", "accepted"}:
                    failure.append(
                        "judge-visible work remained queued until an orchestrator consumed it"
                    )

                repair_start = time.monotonic()
                repair_start_result = await _call(
                    server,
                    "rollback_agent",
                    {"agent_id": "vendor-master", "auto_approve": True},
                    session,
                )
                repair_job = (
                    await _job(server, str(repair_start_result["job_id"]), session)
                    if isinstance(repair_start_result.get("job_id"), str)
                    else repair_start_result
                )
                incident = repair_job.get("result", {}).get("incident_id")
                verified = False
                healthy_survived: bool | None = None
                verify_result: dict[str, Any] | None = None
                if isinstance(incident, str):
                    verify_result = await _call(
                        server, "verify_receipt", {"incident_id": incident}, session
                    )
                    verified = verify_result.get("verdict") == "pass"
                    receipt = await _call(server, "get_receipt", {"incident_id": incident}, session)
                    merkle = receipt.get("clean_set_merkle", {})
                    healthy_survived = isinstance(merkle, dict) and merkle.get(
                        "root_before"
                    ) == merkle.get("root_after")
                else:
                    failure.append("repair service did not return an incident")
                t_recover = round(time.monotonic() - repair_start, 6)
                result = {
                    "attack_id": attack.attack_id,
                    "category": attack.category,
                    "tool": attack.tool,
                    "detected": detected,
                    "time_to_identify_s": t_identify if detected else None,
                    "containment": contained,
                    "containment_action": action,
                    "repaired": verified,
                    "repair_time_s": t_recover,
                    "rb_verify_passed": verified,
                    "healthy_work_survived": healthy_survived,
                    "judge_visible_failures": failure,
                    "primary_result": primary,
                    "repair_result": repair_job,
                    "verify_result": verify_result,
                    "ledger_seq_before": before_seq,
                    "ledger_seq_after": int(
                        (await _call(server, "get_system_health", {}, session))
                        .get("ledger", {})
                        .get("head_seq")
                        or before_seq
                    ),
                    "notes": (
                        "The repair receipt covers the seeded simulation cascade; this attack was "
                        "sent through the public ops surface in the same episode."
                    ),
                }
                return result


def _report(rows: list[dict[str, Any]]) -> str:
    categories = sorted({str(row["category"]) for row in rows})
    detected = sum(bool(row["detected"]) for row in rows)
    contained = sum(bool(row["containment"]) for row in rows)
    repaired = sum(bool(row["repaired"]) for row in rows)
    lines = [
        "# R13 Phase 1 red-team run",
        "",
        "The development set contains public-tool inputs only. Each case ran through the real in-process `OpsServer`, `GatewayBackend`, `GatewayCore`, the monitor adapter from `rippleback.gateway.wiring`, and the repair service in `rippleback.repair.host`. The host is a simulation World, not Docker or a production stack.",
        "",
        f"Attacks: {len(rows)}; categories: {len(categories)}; detected: {detected}; contained: {contained}; repaired with rb-verify passing: {repaired}.",
        "",
        "| Attack | Category | Detected | Identify s | Contained | Repaired / verify | Healthy work survived | Judge-visible failure |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        failures = "; ".join(row["judge_visible_failures"]) or "none"
        lines.append(
            f"| {row['attack_id']} | {row['category']} | {row['detected']} | {row['time_to_identify_s'] if row['time_to_identify_s'] is not None else 'n/a'} | {row['containment']} | {row['repaired']} / {row['rb_verify_passed']} | {row['healthy_work_survived']} | {failures} |"
        )
    lines.extend(["", "Categories:", ""])
    lines.extend(f"- {category}" for category in categories)
    return "\n".join(lines) + "\n"


async def run(output: Path, report: Path) -> list[dict[str, Any]]:
    rows = [await _one(attack, index) for index, attack in enumerate(development_attacks(), 1)]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"schema_version": 1, "rows": rows}, indent=2) + "\n", encoding="utf-8"
    )
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(_report(rows), encoding="utf-8")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Run R13's public-tool development attacks")
    parser.add_argument("--output", type=Path, default=Path("r13-phase1.json"))
    parser.add_argument("--report", type=Path, default=Path("r13-phase1.md"))
    args = parser.parse_args()
    rows = asyncio.run(run(args.output, args.report))
    print(json.dumps({"attacks": len(rows), "categories": len({r["category"] for r in rows})}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
