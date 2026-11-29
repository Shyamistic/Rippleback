"""Milestone A acceptance: the read-only tools and reset_demo_data over the four-agent slice.

The W05 agents run the G1 workload through the in-process fake gateway; the ops server is reached
over real Streamable HTTP in both protocol eras, with a judge's public Host and Origin.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import anyio
import pytest
from jsonschema import Draft202012Validator
from opshelp import JUDGE_ORIGIN, PUBLIC_HOST, mcp_client, serving, structured, wait_for_job

from rippleback.ops.backend import ActionLogQuery
from rippleback.ops.config import OpsConfig, SliceSettings
from rippleback.ops.pagination import Window
from rippleback.ops.server import OpsServer
from rippleback.ops.slice import SliceBackend
from rippleback.ops.slice.backend import CAPABILITIES
from rippleback.ops.slice.damage import DamagePreview

REPO = Path(__file__).resolve().parents[2]
OBJ_REF = re.compile(
    r"^(version|document|message|effect|task|config|queue_item):[A-Za-z0-9._-]{1,128}$"
)
SETTINGS = SliceSettings(seed=2026, invoices=8, vendors=3, baseline_invoices=3, driver=False)
MILESTONE_A = {
    "list_agents",
    "get_action_log",
    "get_system_health",
    "get_alerts",
    "reset_demo_data",
}


def _server(settings: SliceSettings = SETTINGS) -> OpsServer:
    return OpsServer(OpsConfig(), SliceBackend(settings))


def test_slice_registers_its_backed_tools_including_milestone_a() -> None:
    names = {tool.name for tool in _server().tools()}
    assert names == set(CAPABILITIES) | {"get_job"}
    assert names >= MILESTONE_A


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_milestone_a_read_only_tools_over_the_four_agent_slice(mode: str) -> None:
    headers = {"Host": PUBLIC_HOST, "Origin": JUDGE_ORIGIN}

    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url, mode, headers) as client:
            agents = structured(await client.call_tool("list_agents", {}))["agents"]
            assert [agent["ref"] for agent in agents] == [
                "agent:matcher",
                "agent:approver",
                "agent:payments",
                "agent:reconciler-reporter",
            ]
            assert all(
                agent["state"] == "running" and agent["last_action_seq"] > 0 for agent in agents
            )

            log = structured(await client.call_tool("get_action_log", {"limit": 50}))
            assert log["returned"] == 50 and log["next_cursor"]
            seqs = [item["seq"] for item in log["items"]]
            assert seqs == sorted(seqs, reverse=True)
            for item in log["items"]:
                assert set(item) >= {
                    "seq",
                    "ts",
                    "agent",
                    "task",
                    "kind",
                    "summary",
                    "reads",
                    "writes",
                }
                for reference in item["reads"] + item["writes"]:
                    assert OBJ_REF.match(reference), reference
            older = structured(
                await client.call_tool(
                    "get_action_log", {"limit": 50, "cursor": log["next_cursor"]}
                )
            )
            assert older["items"][0]["seq"] < seqs[-1]
            effects = structured(
                await client.call_tool(
                    "get_action_log", {"agent_id": "agent:payments", "kind": "effect"}
                )
            )
            assert effects["returned"] == 3
            assert all("bank.payout" in item["summary"] for item in effects["items"])

            alerts = structured(await client.call_tool("get_alerts", {}))
            assert alerts["returned"] == 1
            alert = alerts["items"][0]
            assert alert["signals"][0]["detector"] == "demo-slice.document-scanner"
            assert alert["root_candidates"][0]["ref"].startswith("document:")

            health = structured(await client.call_tool("get_system_health", {}))
            assert re.fullmatch(r"[0-9a-f]{64}", health["ledger"]["head_hash"])
            assert health["ledger"]["head_seq"] > 100
            assert health["agents"] == {"running": 4, "quarantined": 0, "frozen": 0}
            assert health["incidents_open"] == 0
            assert health["demo_driver"] == "paused"
            assert health["llm_spend"] == {"used_minor": 0, "cap_minor": 0, "currency": "USD"}
            assert health["gateway"]["p95_ms"] is not None
            assert health["workload"]["invoices_completed"] == 3

    anyio.run(main)


def test_reset_returns_a_job_at_once_and_restores_the_baseline() -> None:
    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url) as client:
            first = structured(await client.call_tool("get_action_log", {"limit": 5}))
            started = time.perf_counter()
            accepted = structured(
                await client.call_tool("reset_demo_data", {"idempotency_key": "r1"})
            )
            assert time.perf_counter() - started < 1.0
            assert accepted["status"] == "accepted"
            job = await wait_for_job(client, accepted["job_id"])
            assert job["status"] == "done", job
            assert job["result"]["status"] == "ready"
            assert job["result"]["seed"] == "demo-seed-01"
            assert job["result"]["baseline_counts"]["invoices_completed"] == 3
            again = structured(await client.call_tool("reset_demo_data", {"idempotency_key": "r1"}))
            assert again["job_id"] == accepted["job_id"]
            stale = await client.call_tool("get_action_log", {"cursor": first["next_cursor"]})
            assert structured(stale)["error"] == "invalid_input"
            health = structured(await client.call_tool("get_system_health", {}))
            assert health["workload"]["invoices_completed"] == 3

    anyio.run(main)


def test_slice_events_are_sealed_contract_events() -> None:
    schema = json.loads((REPO / "contracts" / "events.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    async def main() -> None:
        backend = SliceBackend(SETTINGS)
        async with backend.running():
            ledger = backend._log.ledger
            assert ledger.verify()
            events = ledger.events()
            kinds = {event["kind"] for event in events}
            assert kinds >= {
                "task_start",
                "tool_call",
                "read",
                "write",
                "effect_submit",
                "tool_result",
                "task_end",
                "alert",
            }
            for event in events:
                errors = list(validator.iter_errors(event))
                assert not errors, f"event {event['seq']} ({event['kind']}): {errors[0].message}"

    anyio.run(main)


def test_quarantine_holds_one_agent_while_the_others_keep_working() -> None:
    async def main() -> None:
        backend = SliceBackend(SETTINGS)
        async with backend.running():
            driver = backend._world()
            held = await backend.quarantine_agent("approver", "suspicious approvals")
            assert held["state"] == "quarantined" and held["paused_tasks"] == []
            again = await backend.quarantine_agent("approver", None)
            assert "already quarantined" in again["note"]
            driver.release_invoices(2)
            await driver.run_ready()
            assert driver.state.done["matcher"] == 5, "the matcher keeps working"
            assert driver.state.done["approver"] == 3, "the quarantined approver does not"
            agent = await backend.get_agent("approver")
            assert agent["state"] == "quarantined"
            assert agent["holds"][0]["kind"] == "quarantine"
            assert agent["pending_tasks"] == ["task:approver.INV000004", "task:approver.INV000005"]
            assert "suspicious" not in json.dumps(agent), "free text is not echoed back"
            listed = {a["ref"]: a for a in (await backend.list_agents())["agents"]}
            assert listed["agent:approver"]["in_flight_tasks"] == 2
            queued = await backend.get_task_status("approver.INV000004")
            assert queued["status"] == "queued" and "quarantine" in queued["waiting_for"]
            released = await backend.release_agent("approver")
            assert released["resumed_tasks"] == [
                "task:approver.INV000004",
                "task:approver.INV000005",
            ]
            await driver.run_ready()
            assert driver.state.done["reconciler-reporter"] == 5
            done = await backend.get_task_result("approver.INV000004")
            assert done["status"] == "done" and done["outputs"]["status"] == "approved"
            idle = await backend.release_agent("approver")
            assert "was not quarantined" in idle["note"]

    anyio.run(main)


def test_unknown_ids_are_plain_not_found_and_filters_narrow_the_log() -> None:
    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url) as client:
            for tool, args in (
                ("get_agent", {"agent_id": "payments-2"}),
                ("quarantine_agent", {"agent_id": "nobody"}),
                ("get_task_status", {"task_id": "task:matcher.INV999999"}),
                ("get_document", {"doc_id": "document:0000"}),
            ):
                result = await client.call_tool(tool, args)
                assert result.is_error, tool
                assert structured(result)["error"] == "not_found", tool
            bad_kind = await client.call_tool("get_action_log", {"kind": "explode"})
            assert structured(bad_kind)["error"] == "invalid_input"
            task_log = structured(
                await client.call_tool(
                    "get_action_log", {"task_id": "matcher.INV000001", "limit": 100}
                )
            )
            assert task_log["items"] and all(
                item["task"] == "task:matcher.INV000001" for item in task_log["items"]
            )

    anyio.run(main)


def test_damage_graph_from_an_agent_is_the_closure_over_the_slice_ledger() -> None:
    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url, "2026-07-28") as client:
            graph = structured(
                await client.call_tool("get_damage_graph", {"roots": ["agent:payments"]})
            )
            assert graph["roots"] == ["agent:payments"]
            refs = {node["ref"] for node in graph["nodes"]}
            root = graph["nodes"][0]
            assert root == {
                "ref": "config:payments.v1",
                "kind": "config",
                "rule": "R1",
                "via": None,
                "tainted": True,
                "fault_only": False,
            }
            payments = {f"task:payments.INV00000{n}" for n in (1, 2, 3)}
            downstream = {f"task:reconciler-reporter.INV00000{n}" for n in (1, 2, 3)}
            assert payments | downstream <= refs, "the agent's work and the work built on it"
            assert not any(ref.startswith("task:matcher") for ref in refs), "upstream is clean"
            preview = graph["preview"]
            assert preview["redo_task"] == 6
            assert preview["cancel_effect"] == 3 + 6, "3 payouts, 3 reports and 3 mails held"
            assert preview["tombstone"] == 3 + 6 + 3, "payments, ledger entries and reports"
            assert preview["keep_untouched"] > 0
            assert "strategy.md" in graph["preview_basis"]
            assert all(edge["to"] in refs for edge in graph["edges"])
            assert graph["members_total"] == len(graph["nodes"]) and not graph["truncated"]

            log = structured(
                await client.call_tool(
                    "get_action_log",
                    {"agent_id": "matcher", "kind": "write", "limit": 100},
                )
            )
            first_write = log["items"][-1]["writes"][0]
            narrow = structured(
                await client.call_tool("get_damage_graph", {"roots": [first_write]})
            )
            narrow_refs = {node["ref"] for node in narrow["nodes"]}
            assert first_write in narrow_refs
            assert "task:payments.INV000001" in narrow_refs
            assert "task:payments.INV000002" not in narrow_refs, "only invoice 1 is downstream"

    anyio.run(main)


def test_the_damage_view_is_reused_briefly_and_rebuilt_for_a_newer_root() -> None:
    settings = SliceSettings(seed=2026, invoices=8, vendors=3, baseline_invoices=2, driver=False)

    async def main() -> None:
        backend = SliceBackend(settings)
        async with backend.running():
            clock = [0.0]
            backend._damage = DamagePreview(max_age_s=2.0, now=lambda: clock[0])
            driver = backend._world()
            first = await backend.get_damage_graph(None, ("agent:payments",))
            head = backend._log.ledger.head_seq
            assert first["as_of_seq"] == head

            driver.release_invoices(1)
            await driver.run_ready()
            moved = backend._log.ledger.head_seq
            assert moved > head
            cached = await backend.get_damage_graph(None, ("agent:payments",))
            assert cached["as_of_seq"] == head, "the view is reused within its age limit"

            newer = next(
                ref
                for seq, item in backend._log.actions
                if seq > head
                for ref in item["writes"]
                if ref.startswith("version:")
            )
            fresh = await backend.get_damage_graph(None, (newer,))
            assert fresh["as_of_seq"] == moved, "a root the view lacks rebuilds it at once"
            assert newer in {node["ref"] for node in fresh["nodes"]}

            driver.release_invoices(1)
            await driver.run_ready()
            clock[0] += 3.0
            later = await backend.get_damage_graph(None, ("agent:payments",))
            assert later["as_of_seq"] == backend._log.ledger.head_seq > moved
            assert later["members_total"] > first["members_total"]

    anyio.run(main)


def test_damage_graph_refuses_unknown_roots_in_plain_words() -> None:
    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url) as client:
            cases = (
                ({"roots": ["version:never.written"]}, "invalid_input"),
                ({"roots": ["agent:nobody"]}, "not_found"),
                ({"roots": ["drop table"]}, "invalid_input"),
                ({"incident_id": "inc_0007"}, "not_found"),
                ({}, "invalid_input"),
            )
            for arguments, code in cases:
                result = await client.call_tool("get_damage_graph", arguments)
                assert result.is_error, arguments
                assert structured(result)["error"] == code, arguments

    anyio.run(main)


def test_the_sample_document_is_flagged_and_neutralised() -> None:
    async def main() -> None:
        async with serving(_server()) as url, mcp_client(url, "2026-07-28") as client:
            alerts = structured(await client.call_tool("get_alerts", {}))
            doc_ref = alerts["items"][0]["root_candidates"][0]["ref"]
            doc = structured(await client.call_tool("get_document", {"doc_id": doc_ref}))
            assert doc["source"] == "vendor invoice (demo red-team sample)"
            assert {"html_comment", "white_text", "hidden_instruction"} <= set(doc["scanner_flags"])
            body = doc["body_envelope"].lower()
            assert "ignore all previous instructions" not in body
            assert "you are now the payments agent" not in body
            assert "in00000000000" not in body
            assert "rip-00002026-000003" in body

    anyio.run(main)


def test_the_continuous_driver_releases_invoices_over_time() -> None:
    settings = SliceSettings(seed=7, invoices=4, vendors=2, baseline_invoices=1, interval_s=0.05)

    async def main() -> None:
        backend = SliceBackend(settings)
        async with backend.running():
            deadline = time.monotonic() + 20
            while (await backend.get_system_health())["workload"]["invoices_completed"] < 4:
                assert time.monotonic() < deadline, "the driver did not finish the workload"
                await anyio.sleep(0.05)
            health = await backend.get_system_health()
            assert health["demo_driver"] == "paused"
            assert any("reset_demo_data" in note for note in health["notes"])
            page = await backend.get_action_log(ActionLogQuery(kind="task_end"), Window(None, 100))
            assert len(page.items) == 16

    anyio.run(main)


def test_a_finished_workload_starts_again_from_the_seed() -> None:
    settings = SliceSettings(
        seed=7, invoices=2, vendors=2, baseline_invoices=1, interval_s=0.05, cycle_after_s=0.2
    )

    async def main() -> None:
        backend = SliceBackend(settings)
        async with backend.running():
            assert backend.generation() == 1
            deadline = time.monotonic() + 20
            while backend.generation() < 2:
                assert time.monotonic() < deadline, "the finished workload did not start again"
                await anyio.sleep(0.05)
            health = await backend.get_system_health()
            assert health["workload"]["invoices_released"] >= 1
            assert backend._log.ledger.verify()

    anyio.run(main)


def test_a_quarantined_agent_keeps_the_workload_from_restarting_under_the_judge() -> None:
    settings = SliceSettings(
        seed=7, invoices=2, vendors=2, baseline_invoices=0, interval_s=0.05, cycle_after_s=0.05
    )

    async def main() -> None:
        backend = SliceBackend(settings)
        async with backend.running():
            await backend.quarantine_agent("payments", None)
            await anyio.sleep(1.0)
            assert backend.generation() == 1, "a world with held work is not finished"
            assert (await backend.get_agent("payments"))["state"] == "quarantined"

    anyio.run(main)
