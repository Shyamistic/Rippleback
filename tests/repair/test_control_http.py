"""The repair operations over the gateway's control API (HTTP), with job ids."""

from __future__ import annotations

import asyncio

import httpx2

from rippleback.gateway.control_api import ControlAPI
from rippleback.gateway.net import NetPolicy
from rippleback.repair.cascade import GOOD_ACCOUNT, run_cascade
from rippleback.repair.service import RepairService
from rippleback.repair.sim import World

TOKEN = "control-test-token"


def test_rollback_agent_and_execute_run_as_jobs_over_http() -> None:
    async def scenario() -> None:
        async with World.open() as world:
            cascade = await run_cascade(world)
            service = RepairService(world)
            api = ControlAPI(world.core, NetPolicy(frozenset(), frozenset(), False), TOKEN)
            api.repair = service
            transport = httpx2.ASGITransport(app=api, client=("10.30.0.2", 50000))
            headers = {"Authorization": f"Bearer {TOKEN}"}
            async with httpx2.AsyncClient(
                transport=transport, base_url="http://gateway-control:8081", headers=headers
            ) as http:
                assert cascade.root is not None
                service.open_incident("inc_http", (cascade.root,))
                shown = await http.get("/control/v1/incidents/inc_http/preview")
                assert shown.status_code == 200 and shown.json()["counts"]["redo_task"] == 2
                started = await http.post(
                    "/control/v1/incidents/inc_http/execute", json={"idempotency_key": "e1"}
                )
                assert started.status_code == 202
                job_id = started.json()["job_id"]
                assert job_id.startswith("job:")
                job = service.job(job_id)
                assert job.task is not None
                await job.task
                done = await http.get(f"/control/v1/jobs/{job_id}")
                assert done.json()["status"] == "done"
                assert done.json()["result"]["receipt_available"] is True
                repeat = await http.post(
                    "/control/v1/incidents/inc_http/execute", json={"idempotency_key": "e1"}
                )
                assert repeat.json()["job_id"] == job_id
                missing = await http.post("/control/v1/incidents/ghost/execute", json={})
                assert missing.status_code == 404
                bad = await http.post(
                    "/control/v1/agents/vendor-master/rollback", json={"mode": "x"}
                )
                assert bad.status_code == 400
            assert world.state()["vendor_bank_account:VBA-V1"]["account_number"].startswith(
                GOOD_ACCOUNT
            )

    asyncio.run(scenario())
