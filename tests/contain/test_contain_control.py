"""Containment on the control API: per-agent quarantine, freeze and release, idempotently."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
import httpx2
from contain_support import Rig, rig, write_status

from rippleback.gateway.control_api import ControlAPI
from rippleback.gateway.net import NetPolicy

TOKEN = "control-test-credential"
P = "/control/v1"


@asynccontextmanager
async def control() -> AsyncIterator[tuple[Rig, httpx2.AsyncClient]]:
    async with rig() as r:
        api = ControlAPI(r.core, NetPolicy(), TOKEN)
        transport = httpx2.ASGITransport(app=api, client=("10.30.0.2", 50000))
        headers = {"Authorization": f"Bearer {TOKEN}"}
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://gateway:8081", headers=headers
        ) as client:
            yield r, client


def test_quarantine_freeze_and_release_are_idempotent_per_agent() -> None:
    async def run() -> None:
        async with control() as (r, http):
            me = await r.task("a1")
            await r.task("b1")
            first = await http.post(f"{P}/agents/a1/quarantine", json={"reason": "signals"})
            second = await http.post(f"{P}/agents/a1/quarantine", json={})
            assert first.status_code == second.status_code == 200
            assert (
                first.json()
                == second.json()
                == {
                    "ref": "agent:a1",
                    "state": "quarantined",
                    "paused_tasks": [f"task:{me.task_id}"],
                }
            )
            keyed = [
                await http.post(f"{P}/agents/b1/freeze", json={"idempotency_key": "f1"})
                for _ in range(2)
            ]
            assert [k.json()["state"] for k in keyed] == ["frozen", "frozen"]
            agents = {a["agent_id"]: a for a in (await http.get(f"{P}/agents")).json()["agents"]}
            assert agents["a1"]["state"] == "quarantined" and agents["b1"]["state"] == "frozen"
            health = (await http.get(f"{P}/health")).json()
            assert health["agents"] == {"running": 0, "quarantined": 1, "frozen": 1}
            for agent in ("a1", "b1", "b1"):
                released = await http.post(f"{P}/agents/{agent}/release", json={})
                assert released.status_code == 200 and released.json()["state"] == "running"
            missing = await http.post(f"{P}/agents/ghost/freeze", json={})
            assert missing.status_code == 404 and missing.json()["error"] == "not_found"

    anyio.run(run)


def test_release_is_refused_with_409_while_a_fence_covers_the_agent() -> None:
    async def run() -> None:
        async with control() as (r, http):
            bad = await r.task("a1")
            await write_status(r, bad, "invoice:INV-1", "tampered")
            await http.post(f"{P}/agents/a1/quarantine", json={})
            fenced = await http.post(f"{P}/incidents/inc_0012/fence", json={"agent_id": "a1"})
            assert fenced.status_code == 201 and fenced.json()["status"] == "open"
            same = await http.post(f"{P}/incidents/inc_0012/fence", json={"agent_id": "a1"})
            assert same.status_code == 200 and same.json() == fenced.json()
            refused = await http.post(f"{P}/agents/a1/release", json={})
            assert refused.status_code == 409
            assert refused.json()["error"] == "conflict"
            assert refused.json()["message"] == (
                "This agent still has tainted work under an open fence; "
                "repair incident inc_0012 first."
            )
            agents = (await http.get(f"{P}/agents")).json()["agents"]
            assert agents[0]["fenced_by"] == ["inc_0012"]
            state = (await http.get(f"{P}/containment")).json()
            assert state["incidents_open"] == 1 and state["fences"][0]["agents"] == ["a1"]
            got = await http.get(f"{P}/incidents/inc_0012/fence")
            assert got.json()["damage_set_hash"] == fenced.json()["damage_set_hash"]
            for _ in range(2):
                done = await http.post(f"{P}/incidents/inc_0012/fence/release", json={})
                assert done.status_code == 200 and done.json()["status"] == "released"
            assert (await http.post(f"{P}/agents/a1/release", json={})).status_code == 200

    anyio.run(run)


def test_capabilities_holds_halt_and_fence_input_errors() -> None:
    async def run() -> None:
        async with control() as (r, http):
            me = await r.task("a1")
            body = {"tool": "bank.payout"}
            frozen = [await http.post(f"{P}/capabilities/freeze", json=body) for _ in range(2)]
            assert [f.json()["changed"] for f in frozen] == [True, False]
            assert (await http.post(f"{P}/capabilities/freeze", json={})).status_code == 400
            thaw = await http.post(f"{P}/capabilities/unfreeze", json=body)
            assert thaw.json()["changed"] is True
            hold = {"task_id": f"task:{me.task_id}", "tool": "msg.send"}
            assert (await http.post(f"{P}/holds", json=hold)).json()["state"] == "held"
            state = (await http.get(f"{P}/containment")).json()
            assert state["holds"] == [{"task": f"task:{me.task_id}", "tool": "msg.send"}]
            assert (await http.post(f"{P}/holds/release", json=hold)).json()["changed"] is True
            assert (await http.post(f"{P}/halt", json={})).json() == {
                "halted": True,
                "changed": True,
            }
            assert (await http.post(f"{P}/resume", json={})).json()["halted"] is False
            bad_roots = await http.post(f"{P}/incidents/inc_1/fence", json={"roots": ["nope"]})
            assert bad_roots.status_code == 400
            empty = await http.post(f"{P}/incidents/inc_1/fence", json={})
            assert empty.status_code == 400
            ghost = await http.post(f"{P}/incidents/inc_1/fence", json={"roots": ["version:zz"]})
            assert ghost.status_code == 422 and ghost.json()["code"] == "E_ROOT_UNRESOLVED"
            assert (await http.get(f"{P}/incidents/inc_1/fence")).status_code == 404
            gone = await http.post(f"{P}/incidents/inc_1/fence/release", json={})
            assert gone.status_code == 404

    anyio.run(run)
