"""The simulation host: the control API over the repair World, in process and as a process."""

from __future__ import annotations

import asyncio
import base64
import os
import socket
import subprocess
import sys
import time
import zipfile
from io import BytesIO
from typing import Any

import httpx2

from rippleback.repair.host import AGENT_IDS, SimHost

TOKEN = "sim-host-test-token"
PREFIX = "/control/v1"


def _client(sim: SimHost) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000))
    return httpx2.AsyncClient(
        transport=transport,
        base_url="http://sim-host",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )


async def _job(http: httpx2.AsyncClient, job_id: str, until: tuple[str, ...]) -> dict[str, Any]:
    for _ in range(600):
        job: dict[str, Any] = (await http.get(f"{PREFIX}/jobs/{job_id}")).json()
        if job["status"] in until:
            return job
        await asyncio.sleep(0.05)
    raise AssertionError(f"job {job_id} did not settle")


async def _rollback(http: httpx2.AsyncClient, agent: str, mode: str) -> dict[str, Any]:
    started = await http.post(f"{PREFIX}/agents/{agent}/rollback", json={"mode": mode})
    assert started.status_code == 202
    return await _job(http, started.json()["job_id"], ("done", "awaiting_approval", "error"))


def test_the_host_serves_three_agents_and_refuses_a_missing_token() -> None:
    async def scenario() -> None:
        async with SimHost.open(TOKEN) as sim, _client(sim) as http:
            agents = (await http.get(f"{PREFIX}/agents")).json()["agents"]
            assert sorted(a["agent_id"] for a in agents) == sorted(AGENT_IDS)
            anonymous = httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000)),
                base_url="http://sim-host",
            )
            async with anonymous:
                assert (await anonymous.get(f"{PREFIX}/agents")).status_code == 401
                assert (await anonymous.get(f"{PREFIX}/incidents")).status_code == 401

    asyncio.run(scenario())


def test_the_fault_origin_rollback_is_approved_executed_and_exported_with_a_twin() -> None:
    async def scenario() -> None:
        async with SimHost.open(TOKEN) as sim, _client(sim) as http:
            job = await _rollback(http, "vendor-master", "sound")
            assert job["status"] == "awaiting_approval", job
            incident_id = job["result"]["incident_id"]
            shown = (await http.get(f"{PREFIX}/incidents/{incident_id}")).json()
            assert shown["status"] == "awaiting_approval" and len(shown["pending_approval"]) == 2
            assert (await http.get(f"{PREFIX}/incidents/ghost")).status_code == 404

            approval = await http.post(
                f"{PREFIX}/incidents/{incident_id}/approve", json={"approved_by": "judge"}
            )
            assert approval.status_code == 201
            run = await http.post(f"{PREFIX}/incidents/{incident_id}/execute", json={})
            done = await _job(http, run.json()["job_id"], ("done", "error"))
            assert done["status"] == "done" and done["result"]["noop"] is False
            assert done["result"]["counts"]["open_items"] == 0

            again = await http.post(f"{PREFIX}/incidents/{incident_id}/execute", json={})
            repeat = await _job(http, again.json()["job_id"], ("done", "error"))
            assert repeat["result"]["noop"] is True
            assert repeat["result"]["counts"] == done["result"]["counts"]

            exported = (await http.get(f"{PREFIX}/incidents/{incident_id}/bundle")).json()
            assert exported["has_twin"] is True
            raw = base64.b64decode(exported["bundle_zip_b64"])
            assert "receipt.json" in zipfile.ZipFile(BytesIO(raw)).namelist()
            assert (await http.get(f"{PREFIX}/incidents/{incident_id}/receipt")).json()["signature"]

    asyncio.run(scenario())


def test_agent_only_leaves_wrong_records_for_every_agent() -> None:
    async def scenario() -> None:
        async with SimHost.open(TOKEN) as sim, _client(sim) as http:
            for agent in AGENT_IDS:
                job = await _rollback(http, agent, "agent_only")
                assert job["status"] == "done", (agent, job)
                assert job["result"]["wrong_records_left"] >= 3, agent
                assert job["result"]["incident_id"] == f"rollback-{agent}-agent-only"

    asyncio.run(scenario())


def test_rolling_back_payments_repairs_the_records_that_depend_on_it() -> None:
    async def scenario() -> None:
        async with SimHost.open(TOKEN) as sim, _client(sim) as http:
            job = await _rollback(http, "payments", "sound")
            assert job["status"] == "awaiting_approval", job
            incident_id = job["result"]["incident_id"]
            await http.post(
                f"{PREFIX}/incidents/{incident_id}/approve", json={"approved_by": "judge"}
            )
            run = await http.post(f"{PREFIX}/incidents/{incident_id}/execute", json={})
            done = await _job(http, run.json()["job_id"], ("done", "error"))
            assert done["status"] == "done" and done["result"]["counts"]["open_items"] == 0
            # Only the fault origin is compared with the fault-free twin.
            assert (await http.get(f"{PREFIX}/incidents/{incident_id}/bundle")).json()[
                "has_twin"
            ] is False

    asyncio.run(scenario())


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_the_host_runs_as_a_process_serving_the_control_api() -> None:
    port = _free_port()
    env = {**os.environ, "RB_CONTROL_TOKEN": TOKEN}
    process = subprocess.Popen(
        [sys.executable, "-m", "rippleback.repair.host", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}{PREFIX}/agents"
        deadline = time.monotonic() + 60
        answer: httpx2.Response | None = None
        while time.monotonic() < deadline:
            try:
                answer = httpx2.get(url, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=2)
                break
            except httpx2.HTTPError:
                time.sleep(0.3)
        assert answer is not None and answer.status_code == 200
        assert len(answer.json()["agents"]) == 3
        assert httpx2.get(url, timeout=2).status_code == 401
    finally:
        process.terminate()
        process.wait(timeout=15)


def test_the_host_process_needs_a_control_token() -> None:
    env = {k: v for k, v in os.environ.items() if k != "RB_CONTROL_TOKEN"}
    done = subprocess.run(
        [sys.executable, "-m", "rippleback.repair.host"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 2 and "RB_CONTROL_TOKEN" in done.stderr
