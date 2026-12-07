"""R5a acceptance: the Kill Switch loop on the simulation backend, over real Streamable HTTP.

The repair tools run the real closure, fence, repair and receipt code on the simulated World
(`rippleback.repair.host`). Every test reaches the ops server through the SDK client in both
protocol eras the endpoint supports, with a judge's public Host and Origin.
"""

from __future__ import annotations

import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import pytest
from opshelp import JUDGE_ORIGIN, PUBLIC_HOST, mcp_client, serving, structured

from rippleback.ops.config import OpsConfig, SliceSettings
from rippleback.ops.server import OpsServer
from rippleback.ops.sim_backend import CAPABILITIES, SimulationBackend
from rippleback.ops.slice.backend import CAPABILITIES as SLICE_CAPABILITIES

SETTINGS = SliceSettings(seed=2026, invoices=8, vendors=3, baseline_invoices=2, driver=False)
HEADERS = {"Host": PUBLIC_HOST, "Origin": JUDGE_ORIGIN}
# rb-verify lives in its own environment, built by `make setup` (as tests/repair uses it).
_VERIFY_BIN = Path(__file__).resolve().parents[2] / "verify" / ".venv"
RB_VERIFY = (
    _VERIFY_BIN / "Scripts" / "rb-verify.exe"
    if os.name == "nt"
    else _VERIFY_BIN / "bin" / "rb-verify"
)
ERAS = ["legacy", "2026-07-28"]
SETTLED = ("done", "error", "awaiting_approval")
NEW_TOOLS = {
    "rollback_agent",
    "approve_repair",
    "execute_repair",
    "get_receipt",
    "verify_receipt",
    "list_incidents",
    "get_incident",
}


def _server() -> OpsServer:
    config = OpsConfig(backend="simulation", slice=SETTINGS)
    return OpsServer(config, SimulationBackend(config))


async def _settled(client: Any, job_id: str, deadline_s: float = 60.0) -> dict[str, Any]:
    started = time.monotonic()
    while True:
        job = structured(await client.call_tool("get_job", {"job_id": job_id}))
        if job["status"] in SETTLED:
            return job
        assert time.monotonic() - started < deadline_s, f"job {job_id} did not settle: {job}"
        await anyio.sleep(0.05)


def _run(scenario: Callable[[Any], Awaitable[None]], mode: str) -> None:
    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url, mode, HEADERS) as client:
            await scenario(client)

    anyio.run(main)


async def _rollback(client: Any, agent: str = "vendor-master", **extra: Any) -> dict[str, Any]:
    started = structured(await client.call_tool("rollback_agent", {"agent_id": agent, **extra}))
    assert started["status"] == "accepted" and started["job_id"].startswith("job:")
    return await _settled(client, started["job_id"])


def test_the_simulation_adds_the_repair_tools_to_the_thirteen_existing_ones() -> None:
    names = {tool.name for tool in _server().tools()}
    assert names == set(CAPABILITIES) | {"get_job"}
    assert names >= SLICE_CAPABILITIES | NEW_TOOLS | {"get_job"}
    assert len(names) == 20


@pytest.mark.parametrize("mode", ERAS)
def test_the_endpoint_says_it_is_a_simulation(mode: str) -> None:
    async def scenario(client: Any) -> None:
        listed = await client.list_tools()
        assert len(listed.tools) == 20
        for tool in listed.tools:
            assert "Simulation:" in (tool.description or ""), tool.name
        alerts = next(t for t in listed.tools if t.name == "get_alerts")
        assert "stand-in document scanner" in (alerts.description or "")
        health = structured(await client.call_tool("get_system_health", {}))
        assert health["backend"] == "simulation"
        assert health["repair_simulation"]["agents"] == [
            "vendor-master",
            "payments",
            "reconciler-reporter",
        ]
        assert health["incidents_open"] == 0

    _run(scenario, mode)


def test_the_instructions_name_the_simulation_and_not_the_monitor() -> None:
    instructions = _server().lowlevel.instructions or ""
    assert "SIMULATION" in instructions
    assert "stand-in document scanner" in instructions
    assert "what the monitor flagged" not in instructions


@pytest.mark.parametrize("mode", ERAS)
def test_rollback_approve_execute_and_receipt(mode: str) -> None:
    async def scenario(client: Any) -> None:
        job = await _rollback(client)
        assert job["status"] == "awaiting_approval", job
        result = job["result"]
        incident_id = result["incident_id"]
        assert result["mode"] == "damage_set" and result["status"] == "awaiting_approval"
        pending = [item for item in result["open_items"] if item["approval"] == "pending"]
        assert len(pending) == 2 and result["counts"]["tasks_redone"] > 0

        early = structured(await client.call_tool("execute_repair", {"incident_id": incident_id}))
        assert early["error"] == "conflict" and "approve_repair" in early["message"]

        shown = structured(await client.call_tool("get_incident", {"incident_id": incident_id}))
        assert shown["status"] == "awaiting_approval"
        listed = structured(await client.call_tool("list_incidents", {}))
        assert [i["incident_id"] for i in listed["items"]] == [incident_id]
        graph = structured(await client.call_tool("get_damage_graph", {"incident_id": incident_id}))
        assert graph["as_of_seq"] > 0 and graph["members_total"] == result["counts"]["damage_set"]

        approved = structured(
            await client.call_tool("approve_repair", {"incident_id": incident_id})
        )
        assert approved == {"incident_id": incident_id, "status": "approved", "pending_items": 0}
        again = structured(await client.call_tool("approve_repair", {"incident_id": incident_id}))
        assert again == approved

        started = structured(await client.call_tool("execute_repair", {"incident_id": incident_id}))
        finished = await _settled(client, started["job_id"])
        assert finished["status"] == "done", finished
        assert finished["result"]["status"] == "repaired"
        assert finished["result"]["counts"]["open_items"] == 0
        assert finished["result"]["counts"]["effects_compensated"] == 2

        receipt = structured(await client.call_tool("get_receipt", {"incident_id": incident_id}))
        assert receipt["incident_id"] == incident_id and receipt["signature"]
        assert (
            receipt["clean_set_merkle"]["root_before"] == receipt["clean_set_merkle"]["root_after"]
        )

        second = structured(await client.call_tool("execute_repair", {"incident_id": incident_id}))
        noop = await _settled(client, second["job_id"])
        assert noop["status"] == "done" and noop["result"]["noop"] is True
        assert noop["result"]["counts"] == finished["result"]["counts"]
        assert (
            structured(await client.call_tool("get_receipt", {"incident_id": incident_id}))
            == receipt
        )
        closed = structured(await client.call_tool("get_incident", {"incident_id": incident_id}))
        assert closed["status"] == "repaired"

    _run(scenario, mode)


def test_auto_approve_finishes_the_repair_in_one_job() -> None:
    async def scenario(client: Any) -> None:
        job = await _rollback(client, auto_approve=True)
        assert job["status"] == "done", job
        assert job["result"]["status"] == "repaired" and job["result"]["counts"]["open_items"] == 0

    _run(scenario, "legacy")


@pytest.mark.parametrize("mode", ERAS)
def test_agent_only_undo_leaves_wrong_records(mode: str) -> None:
    async def scenario(client: Any) -> None:
        job = await _rollback(client, mode="agent_only")
        assert job["status"] == "done", job
        result = job["result"]
        assert result["mode"] == "agent_only" and result["receipt_available"] is False
        assert result["wrong_records_left"] >= 3
        assert len(result["wrong_record_keys"]) == result["wrong_records_left"]
        incident_id = result["incident_id"]
        refused = structured(await client.call_tool("execute_repair", {"incident_id": incident_id}))
        assert refused["error"] == "conflict"
        no_receipt = structured(await client.call_tool("get_receipt", {"incident_id": incident_id}))
        assert no_receipt["error"] == "not_found"

    _run(scenario, mode)


def test_every_demo_agent_can_be_rolled_back_and_others_get_a_plain_error() -> None:
    async def scenario(client: Any) -> None:
        for agent in ("payments", "reconciler-reporter"):
            job = await _rollback(client, agent)
            assert job["status"] in ("done", "awaiting_approval"), (agent, job)
            assert job["result"]["incident_id"] == f"rollback-{agent}"
        missing = structured(await client.call_tool("rollback_agent", {"agent_id": "matcher"}))
        assert missing["error"] == "not_found" and "vendor-master" in missing["message"]
        unknown = structured(await client.call_tool("get_receipt", {"incident_id": "inc_9999"}))
        assert unknown["error"] == "not_found"
        bad = structured(await client.call_tool("approve_repair", {"incident_id": "inc_9999"}))
        assert bad["error"] == "not_found"

    _run(scenario, "legacy")


def test_reset_demo_data_restores_the_repair_scenario() -> None:
    async def scenario(client: Any) -> None:
        first = await _rollback(client, auto_approve=True)
        assert first["result"]["status"] == "repaired"
        repeat = await _rollback(client)
        assert repeat["result"]["noop"] is True

        started = structured(await client.call_tool("reset_demo_data", {}))
        job = await _settled(client, started["job_id"])
        assert job["status"] == "done", job
        assert structured(await client.call_tool("list_incidents", {}))["items"] == []

        fresh = await _rollback(client)
        assert fresh["status"] == "awaiting_approval"

    _run(scenario, "legacy")


def test_verify_receipt_runs_the_independent_verifier(monkeypatch: pytest.MonkeyPatch) -> None:
    assert RB_VERIFY.exists(), f"{RB_VERIFY} is missing: run `.\\make.ps1 setup` or `make setup`"
    monkeypatch.setenv("RB_VERIFY_BIN", str(RB_VERIFY))

    async def scenario(client: Any) -> None:
        job = await _rollback(client, auto_approve=True)
        incident_id = job["result"]["incident_id"]
        report = structured(await client.call_tool("verify_receipt", {"incident_id": incident_id}))
        assert report["verdict"] == "pass", report
        results = {check["id"]: check["result"] for check in report["checks"]}
        assert results == dict.fromkeys(range(1, 9), "pass"), report
        assert "simulation" in report["ran_on"]

    _run(scenario, "2026-07-28")


def test_verify_receipt_rejects_a_stale_receipt_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """AgenTrust case 3: an old signed receipt must not pass as current (D00-72)."""
    assert RB_VERIFY.exists(), f"{RB_VERIFY} is missing: run `.\\make.ps1 setup` or `make setup`"
    monkeypatch.setenv("RB_VERIFY_BIN", str(RB_VERIFY))

    async def scenario(client: Any) -> None:
        job = await _rollback(client, auto_approve=True)
        incident_id = job["result"]["incident_id"]
        chain = structured(await client.call_tool("get_receipt", {"incident_id": incident_id}))[
            "chain"
        ]
        head, digest = int(chain["head_seq"]), str(chain["head_hash"])
        ask = {"incident_id": incident_id}
        plain = structured(await client.call_tool("verify_receipt", ask))
        assert plain["verdict"] == "pass" and "freshness" not in plain
        assert "bundle" not in plain
        kept = structured(await client.call_tool("verify_receipt", {**ask, "include_bundle": True}))
        assert kept["verdict"] == "pass" and kept["bundle"], "the checked bundle is returned (OPS-26)"
        current = {**ask, "current_head": f"{head}:{digest}", "max_lag_events": 0}
        fresh = structured(await client.call_tool("verify_receipt", current))
        assert fresh["verdict"] == "pass" and fresh["freshness"]["result"] == "pass", fresh
        later = {**ask, "current_head": f"{head + 25}:{'a' * 64}", "max_lag_events": 10}
        stale = structured(await client.call_tool("verify_receipt", later))
        assert stale["verdict"] == "fail", stale
        assert stale["freshness"]["code"] == "E_RECEIPT_STALE" and stale["freshness"]["lag"] == 25
        assert all(check["result"] == "pass" for check in stale["checks"][:7])
        no_head = await client.call_tool("verify_receipt", {**ask, "max_lag_events": 0})
        assert no_head.is_error and "live ledger head" in str(no_head.content[0].text)
        bad = await client.call_tool("verify_receipt", {**ask, "current_head": "nonsense"})
        assert bad.is_error and "SEQ:HASH" in str(bad.content[0].text)

    _run(scenario, "2026-07-28")
