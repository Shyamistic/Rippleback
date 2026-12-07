"""Two judges at once on one endpoint (R9, OPS-22): ownership, a guarded reset, limits, timings.
Two MCP sessions, named by `X-Rippleback-Session`, share one simulation world over real Streamable
HTTP, in both protocol eras. Session A repairs the planted fault; session B cannot see A's ids,
cannot reset the world or start a second repair of the same agent while A's incident is open, and
can reset once A has finished. The repair, the receipt and `rb-verify` are the real code on the
simulated World, not Docker. The last test uses the real control API for task isolation.
"""

from __future__ import annotations

import json
import time
from typing import Any

import anyio
import pytest
from opshelp import JUDGE_ORIGIN, PUBLIC_HOST, mcp_client, serving, structured
from test_ops_simulation import ERAS, RB_VERIFY, SETTINGS, SETTLED, _server

from rippleback.ops.config import OpsConfig
from rippleback.ops.server import OpsServer
from rippleback.ops.sim_backend import SimulationBackend
from rippleback.sessions import Limits, SessionRegistry


def headers(session: str) -> dict[str, str]:
    return {"Host": PUBLIC_HOST, "Origin": JUDGE_ORIGIN, "X-Rippleback-Session": session}


async def settled(client: Any, job_id: str) -> dict[str, Any]:
    started = time.monotonic()
    while True:
        job = structured(await client.call_tool("get_job", {"job_id": job_id}))
        if job["status"] in SETTLED:
            return job
        assert time.monotonic() - started < 60, job
        await anyio.sleep(0.05)


@pytest.mark.parametrize("mode", ERAS)
def test_two_sessions_each_submit_and_one_repairs_while_the_other_is_kept_out(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RB_VERIFY_BIN", str(RB_VERIFY))

    async def main() -> None:
        async with (
            serving(_server()) as url,
            mcp_client(url, mode, headers("judge-a")) as a,
            mcp_client(url, mode, headers("judge-b")) as b,
        ):
            # A starts its repair and stops at the approval.
            started = structured(await a.call_tool("rollback_agent", {"agent_id": "vendor-master"}))
            job = await settled(a, started["job_id"])
            assert job["status"] == "awaiting_approval", job
            incident = job["result"]["incident_id"]

            # B can neither see it, nor wipe it, nor repair the same agent over it.
            seen = structured(await b.call_tool("get_incident", {"incident_id": incident}))
            assert seen["incident_id"] == incident, "an incident is readable by every session"
            listed = structured(await b.call_tool("list_incidents", {}))["items"]
            assert incident in [i["incident_id"] for i in listed]
            owned = structured(await b.call_tool("approve_repair", {"incident_id": incident}))
            assert owned["status"] == "incident_owned", owned
            assert "belongs to session" in owned["note"] and "expires in" in owned["note"]
            assert "Nothing was changed" in owned["note"]
            wiped = structured(await b.call_tool("reset_demo_data", {}))
            assert wiped["status"] == "reset_refused" and incident in wiped["note"]
            assert "Nothing was changed" in wiped["note"] and "Traceback" not in wiped["note"]
            assert "expires in" in wiped["note"], "the refusal says how long until it expires"
            busy = structured(await b.call_tool("rollback_agent", {"agent_id": "vendor-master"}))
            assert busy["status"] == "incident_in_use" and "Another session" in busy["note"]
            still = structured(await a.call_tool("get_incident", {"incident_id": incident}))
            assert still["status"] == "awaiting_approval", "B changed nothing"

            # A finishes: the receipt verifies, the timings come from ledger points.
            await a.call_tool("approve_repair", {"incident_id": incident})
            run = structured(await a.call_tool("execute_repair", {"incident_id": incident}))
            assert (await settled(a, run["job_id"]))["result"]["status"] == "repaired"
            shown = structured(await a.call_tool("get_incident", {"incident_id": incident}))
            timings = shown["timings"]
            assert {"t_identify_s", "t_contain_s", "t_recover_s", "approval_wait_s"} <= set(timings)
            assert all(timings[k] >= 0 for k in ("t_identify_s", "t_contain_s", "t_recover_s"))
            assert timings["points"]["approved_seq"] is not None
            assert "ledger event timestamps" in timings["measures"]["source"]
            assert shown["verify_summary"]["healthy_records_unchanged_by_hash"]["count"] > 0
            receipt = structured(await a.call_tool("get_receipt", {"incident_id": incident}))
            assert receipt["ops_summary"]["timings"] == timings
            verdict = structured(await a.call_tool("verify_receipt", {"incident_id": incident}))
            assert verdict["verdict"] == "pass", verdict

            # With A's incident repaired, B's reset goes through.
            reset = structured(await b.call_tool("reset_demo_data", {}))
            assert reset["status"] == "accepted"

    anyio.run(main)


def test_a_finished_session_that_left_an_incident_open_does_not_wedge_the_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live bug 1: a session left an incident open and every reset answered 'refused' for ever."""
    monkeypatch.setenv("RB_VERIFY_BIN", str(RB_VERIFY))

    async def main() -> None:
        clock = {"t": 1000.0}
        server = _server()
        server._now = lambda: clock["t"]
        async with (
            serving(server) as url,
            mcp_client(url, "legacy", headers("judge-a")) as a,
            mcp_client(url, "legacy", headers("judge-b")) as b,
        ):
            started = structured(await a.call_tool("rollback_agent", {"agent_id": "vendor-master"}))
            job = await settled(a, started["job_id"])
            assert job["status"] == "awaiting_approval", job
            incident = job["result"]["incident_id"]
            clock["t"] += 300  # five minutes later, a is still live
            refused = structured(await b.call_tool("reset_demo_data", {}))
            assert refused["status"] == "reset_refused"
            assert "expires in about 5 minutes" in refused["note"], refused["note"]
            mutate = structured(await b.call_tool("execute_repair", {"incident_id": incident}))
            assert mutate["status"] == "incident_owned"
            clock["t"] += 301  # a has made no call for more than ten minutes
            seen = structured(await b.call_tool("get_incident", {"incident_id": incident}))
            assert seen["incident_id"] == incident
            # B may now act on what A left, and a reset no longer waits for A.
            approved = structured(await b.call_tool("approve_repair", {"incident_id": incident}))
            assert approved.get("status") != "incident_owned", approved
            reset = structured(await b.call_tool("reset_demo_data", {}))
            assert reset["status"] == "accepted", reset

    anyio.run(main)


def test_only_the_session_that_quarantined_an_agent_releases_it_until_that_session_expires() -> (
    None
):
    async def main() -> None:
        clock = {"t": 50.0}
        server = _server()
        server._now = lambda: clock["t"]
        async with serving(server):
            held = await server.call("quarantine_agent", {"agent_id": "payments"}, None, "judge-a")
            assert not held.is_error, held.structured_content
            refused = await server.call("release_agent", {"agent_id": "payments"}, None, "judge-b")
            note = refused.structured_content
            assert note["status"] == "incident_owned" and "belongs to session" in note["note"]
            assert "expires in" in note["note"] and "Nothing was changed" in note["note"]
            assert (await server.call("get_agent", {"agent_id": "payments"})).structured_content[
                "state"
            ] == "quarantined"
            own = await server.call("release_agent", {"agent_id": "payments"}, None, "judge-a")
            assert not own.is_error and own.structured_content["state"] == "running"
            await server.call("quarantine_agent", {"agent_id": "payments"}, None, "judge-a")
            clock["t"] += 601
            later = await server.call("release_agent", {"agent_id": "payments"}, None, "judge-b")
            assert not later.is_error and later.structured_content["state"] == "running"

    anyio.run(main)


@pytest.mark.parametrize("mode", ERAS)
def test_a_judge_who_names_the_root_gets_the_same_repair_path_and_a_receipt(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RB_VERIFY_BIN", str(RB_VERIFY))

    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url, mode, headers("judge-c")) as c:
            bad = structured(
                await c.call_tool(
                    "rollback_agent", {"root": "invoice:NO-SUCH", "auto_approve": True}
                )
            )
            missed = await settled(c, bad["job_id"])
            assert missed["status"] == "error" or "ledger holds nothing" in str(missed), missed
            started = structured(
                await c.call_tool(
                    "rollback_agent",
                    {"root": "vendor_bank_account:VBA-V1", "auto_approve": True},
                )
            )
            job = await settled(c, started["job_id"])
            assert job["status"] == "done", job
            result = job["result"]
            assert result["status"] == "repaired"
            assert result["root_declared_by_operator"] == "vendor_bank_account:VBA-V1"
            incident = result["incident_id"]
            assert incident.startswith("declared-")
            verdict = structured(await c.call_tool("verify_receipt", {"incident_id": incident}))
            assert verdict["verdict"] == "pass", verdict
            shown = structured(await c.call_tool("get_incident", {"incident_id": incident}))
            assert shown["timings"]["t_recover_s"] >= 0

    anyio.run(main)


def test_a_session_over_its_limit_gets_a_sentence_not_a_trace() -> None:
    async def main() -> None:
        config = OpsConfig(backend="simulation", slice=SETTINGS)
        server = OpsServer(config, SimulationBackend(config))
        server.sessions = SessionRegistry(Limits(requests_per_minute=4, model_actions=1))
        async with serving(server) as url, mcp_client(url, "legacy", headers("judge-d")) as d:
            first = structured(await d.call_tool("rollback_agent", {"agent_id": "payments"}))
            assert first["status"] == "accepted"
            second = structured(await d.call_tool("rollback_agent", {"agent_id": "payments"}))
            assert second["status"] == "spend_limit" and "model budget" in second["note"]
            for _ in range(5):
                answer = structured(await d.call_tool("list_agents", {}))
            assert answer["status"] == "rate_limit" and "Wait a minute" in answer["note"]
            assert "Traceback" not in str(answer)

    anyio.run(main)


def test_two_sessions_submit_tasks_and_each_reads_only_its_own_result() -> None:
    """The real control API in process: A's and B's sealed prompts are taken in turn, and each
    session's `get_task_result` answers its own task and calls the other's unknown."""
    from test_ops_gateway_real import CONFIG, rig

    async def main() -> None:
        async with rig() as stack:
            backend = stack.backend()
            async with backend.running():
                server = OpsServer(CONFIG, backend)
                async with server.jobs.running():
                    a = (
                        await server.call("submit_task", {"prompt": "Write a note."}, session="a")
                    ).structured_content
                    b = (
                        await server.call("submit_task", {"prompt": "Plan a trip."}, session="b")
                    ).structured_content
                    assert a["task_id"] != b["task_id"]
                    for who in ("a", "b"):
                        answer = json.dumps({"outcome": "done", "answer": f"answer for {who}"})
                        await stack.run_task("orchestrator", intake=True, detail=answer)
                    seen = {}
                    for me, mine, other in (("a", a, b), ("b", b, a)):
                        own = await server.call(
                            "get_task_result", {"task_id": mine["task_id"]}, session=me
                        )
                        seen[me] = own.structured_content["outputs"]["answer"]
                        foreign = await server.call(
                            "get_task_result", {"task_id": other["task_id"]}, session=me
                        )
                        assert foreign.structured_content["error"] == "not_found"
                    assert seen == {"a": "answer for a", "b": "answer for b"}

    anyio.run(main)
