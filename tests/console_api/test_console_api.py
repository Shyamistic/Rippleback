"""The console API: the loop from alert to verified receipt on the simulation host, the control
credential's reach, and the three-way comparison of executed strategies (R6)."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest

from rippleback.console_api import ConsoleConfig, create_app
from rippleback.console_api.app import _pump
from rippleback.console_api.backends import GatewayBackend
from rippleback.console_api.compare import score
from rippleback.console_api.config import ConfigError
from rippleback.console_api.control import ControlClient
from rippleback.console_api.service import ConsoleService
from rippleback.console_api.verify import verifier_command
from rippleback.repair.host import SimHost

ROOT = Path(__file__).resolve().parents[2]
INCIDENT = "rollback-vendor-master"
JSON = {"Content-Type": "application/json"}


def _verifier_env() -> None:
    """Point the console at the verifier `make setup` builds in verify/.venv, when it exists."""
    for name in ("rb-verify.exe", "rb-verify"):
        for folder in ("Scripts", "bin"):
            candidate = ROOT / "verify" / ".venv" / folder / name
            if candidate.exists():
                os.environ.setdefault("RB_VERIFY_BIN", str(candidate))
                return


async def _until(
    check: Callable[[], Awaitable[Any]], what: str, *, seconds: float = 20.0
) -> tuple[Any, float]:
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        found = await check()
        if found:
            return found, time.monotonic() - started
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


class _Console:
    def __init__(self, http: httpx2.AsyncClient) -> None:
        self.http = http

    async def get(self, path: str) -> Any:
        response = await self.http.get(path)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    async def post(self, path: str, body: dict[str, Any], status: int = 200) -> Any:
        response = await self.http.post(path, json=body)
        assert response.status_code == status, (path, response.status_code, response.text)
        return response.json()

    async def incident(self) -> dict[str, Any]:
        found = [
            i for i in (await self.get("/incidents"))["incidents"] if i["incident_id"] == INCIDENT
        ]
        return found[0]

    async def reaches(self, status: str) -> dict[str, Any]:
        async def check() -> dict[str, Any] | None:
            incident = await self.incident()
            return incident if incident["status"] == status else None

        found, _ = await _until(check, f"status {status}")
        return found  # type: ignore[no-any-return]


def _run(scenario: Callable[[Any, _Console], Awaitable[None]]) -> None:
    async def main() -> None:
        app = create_app(ConsoleConfig(pace_ms=0, poll_ms=20))
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://console") as http:
                await scenario(app, _Console(http))

    asyncio.run(main())


def test_the_loop_runs_from_the_alert_to_a_verified_receipt_and_the_comparison_follows() -> None:
    _verifier_env()

    async def scenario(app: Any, console: _Console) -> None:
        health = await console.get("/health")
        assert health["backend"] == "simulation" and "SIMULATION" in health["note"]

        # The alert names the root; the incident is open and nothing is fenced yet.
        incident = await console.incident()
        assert incident["status"] == "open" and incident["mode"] == "sim"
        assert incident["alert"]["root_candidates"][0].startswith("version:")
        assert incident["alert"]["ts"] and incident["stopwatch"] is None
        assert (await console.get(f"/api/incidents/{INCIDENT}/graph"))["nodes"]
        assert (await console.get("/baselines/" + INCIDENT))["state"] == "waiting"

        # Quarantine, then fence and plan. A fence stands afterwards, so release is refused.
        agent = "vendor-master"
        assert (await console.post(f"/agents/{agent}/quarantine", {"reason": "alert"}))[
            "state"
        ] == ("quarantined")
        contained = await console.post("/contain", {"incident_id": INCIDENT}, 200)
        assert contained["agent_id"] == agent
        waiting = await console.reaches("awaiting_approval")
        assert waiting["pending_approval"] and waiting["counts_source"] == "receipt"
        refused = await console.http.post(f"/agents/{agent}/release", json={})
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "CONFLICT"
        plan = await console.get(f"/preview?incident_id={INCIDENT}")
        assert plan["requires_approval"] and plan["steps"] and plan["status"] == "ready"

        # Approval: its time is the approval event's ledger time, not a clock of the service.
        approval = await console.post("/approve", {"incident_id": INCIDENT, "approved_by": "judge"})
        seq = approval["approval_event"]["seq"]
        [event] = (await console.get(f"/events?since_seq={seq}&limit=1"))["events"]
        assert event["kind"] == "approval" and approval["approved_at"] == event["ts"]
        assert approval["approval_event"]["hash"] == event["hash"]
        assert (await console.incident())["status"] == "approved"

        # Execute; the comparison appears within 10 s of the repair finishing.
        await console.post("/execute", {"incident_id": INCIDENT}, 200)
        repaired = await console.reaches("repaired")
        assert repaired["stopwatch"]["verified"]["ts"] and repaired["counts"]["restored"] >= 1
        finished = time.monotonic()

        async def three() -> dict[str, Any] | None:
            body = await console.get(f"/baselines/{INCIDENT}")
            return body if len(body["baselines"]) == 3 else None

        body, _ = await _until(three, "the three-way comparison", seconds=10.0)
        assert time.monotonic() - finished < 10.0
        by_id = {b["id"]: b for b in body["baselines"]}
        assert set(by_id) == {"rippleback", "agent-only-undo", "snapshot-restore"}
        assert all(b["executed"] for b in by_id.values())
        rippleback, b1, b2 = (
            by_id[i] for i in ("rippleback", "agent-only-undo", "snapshot-restore")
        )
        assert rippleback["wrong_count"] == 0 and rippleback["healthy_lost_count"] == 0
        assert rippleback["damage_recall"] == 1.0 and rippleback["healthy_retention"] == 1.0
        assert b1["wrong_count"] > 0 and b1["damage_recall"] < 1.0
        assert b2["healthy_lost_count"] > 0 and b2["healthy_retention"] < 1.0

        # The receipt and the independent verifier's eight checks.
        receipt = await console.get(f"/receipt?incident_id={INCIDENT}")
        assert receipt["stopwatch"] == repaired["stopwatch"]
        if verifier_command() is None:
            missing = await console.http.post("/verify", json={"incident_id": INCIDENT})
            assert missing.status_code == 501
            return
        verdict = await console.post("/verify", {"incident_id": INCIDENT})
        assert verdict["verdict"] == "pass", verdict
        assert [c["result"] for c in verdict["checks"]] == ["pass"] * 8
        assert (await console.incident())["status"] == "verified"

    _run(scenario)


def test_a_bad_request_gets_the_contract_error_shape() -> None:
    async def scenario(app: Any, console: _Console) -> None:
        cases = [
            (await console.http.get("/preview?incident_id=nope"), 404),
            (await console.http.post("/approve", json={"incident_id": INCIDENT}), 400),
            (await console.http.post("/approve", content=b"x"), 400),
            (
                await console.http.post(
                    "/approve", json={"incident_id": "nope", "approved_by": "a"}
                ),
                404,
            ),
        ]
        for response, status in cases:
            assert response.status_code == status, response.text
            assert set(response.json()["error"]) == {"code", "message"}

    _run(scenario)


def test_the_stream_replays_the_ledger_in_order_and_announces_state_changes() -> None:
    class Socket:
        def __init__(self, app: Any) -> None:
            self.app, self.messages = app, []
            self.query_params = {"incident_id": INCIDENT}

        async def send_json(self, message: dict[str, Any]) -> None:
            self.messages.append(message)

    async def scenario(app: Any, console: _Console) -> None:
        socket = Socket(app)
        incident = await console.incident()
        pump = asyncio.create_task(_pump(socket, app.state.service, app.state.config, incident))  # type: ignore[arg-type]

        async def complete() -> bool:
            return any(m["type"] == "replay_complete" for m in socket.messages)

        await _until(complete, "replay_complete")
        events = [m["event"] for m in socket.messages if m["type"] == "event"]
        seqs = [e["seq"] for e in events]
        assert seqs == list(range(1, len(seqs) + 1))
        assert socket.messages[0]["type"] == "replay_started"
        done = next(m for m in socket.messages if m["type"] == "replay_complete")
        assert done["head_hash"] == events[-1]["hash"] and done["head_seq"] == seqs[-1]
        assert events[-1]["kind"] == "alert"
        await console.post("/contain", {"incident_id": INCIDENT})

        async def moved() -> bool:
            return any(m["type"] == "state" for m in socket.messages) and any(
                m["type"] == "event" and m["event"]["kind"] == "fence" for m in socket.messages
            )

        await _until(moved, "a state message and the fence event")
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)

    _run(scenario)


def test_the_gateway_backend_serves_the_same_contract_from_a_control_api() -> None:
    """The gateway backend reads the control API only. Here the control API is the simulation
    host's (the routes are the real gateway's); the real stack awaits R2b."""

    async def scenario() -> None:
        token = "gateway-backend-test"
        async with SimHost.open(token) as sim:
            transport = httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000))
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://gateway-control",
                headers={"Authorization": f"Bearer {token}"},
            ) as client:
                service = ConsoleService(GatewayBackend(ControlClient(client)))
                assert (await service.health())["backend"] == "gateway"
                assert (await service.health())["comparison_available"] is False
                await sim.service.rollback_agent("vendor-master", mode="sound")
                shown = await _until_incident(service)
                assert shown["mode"] == "docker" and shown["roots"][0]["ref"].startswith("task:")
                assert (await service.baselines(shown["incident_id"]))["state"] == "unavailable"
                head_seq, _ = await service.backend.head()
                assert (await service.events(1, 5))[0]["seq"] == 1 and head_seq > 5
                await service.close()

    asyncio.run(scenario())


async def _until_incident(service: ConsoleService) -> dict[str, Any]:
    async def check() -> dict[str, Any] | None:
        found = await service.incidents()
        return found[0] if found else None

    found, _ = await _until(check, "an incident")
    return found  # type: ignore[no-any-return]


def test_score_counts_what_is_still_wrong_and_what_healthy_work_was_lost() -> None:
    twin = {"a": ("t", {"v": 1}), "b": ("t", {"v": 2}), "c": ("t", {"v": 3})}
    before = {"a": ("t", {"v": 9}), "b": twin["b"], "c": twin["c"], "x": ("t", {"v": 0})}
    after = {"a": twin["a"], "c": ("t", {"v": 8}), "x": before["x"]}  # a fixed; b gone; c changed
    result = score(before, after, twin)
    assert result["damage_total"] == 2 and result["healthy_total"] == 2
    assert result["wrong_records"] == ["b", "c", "x"]
    assert result["healthy_records_lost"] == ["b", "c"]
    assert result["damage_recall"] == 0.5 and result["healthy_retention"] == 0.0


def test_the_service_listens_on_loopback_and_needs_the_token_for_a_real_stack() -> None:
    assert ConsoleConfig.from_env({}).host == "127.0.0.1"
    with pytest.raises(ConfigError, match="loopback"):
        ConsoleConfig.from_env({"RB_CONSOLE_HOST": "0.0.0.0"})
    assert ConsoleConfig.from_env(
        {"RB_CONSOLE_HOST": "0.0.0.0", "RB_CONSOLE_ALLOW_ALL_INTERFACES": "1"}
    ).allow_all_interfaces
    with pytest.raises(ConfigError, match="RB_CONTROL_TOKEN"):
        ConsoleConfig.from_env({"RB_CONSOLE_BACKEND": "gateway"})
    with pytest.raises(ConfigError, match="RB_CONSOLE_BACKEND"):
        ConsoleConfig.from_env({"RB_CONSOLE_BACKEND": "cloud"})


def test_the_console_is_not_part_of_the_public_deployment() -> None:
    for name in ("deploy/prod/compose.yaml", "deploy/prod/Caddyfile.template"):
        assert "console" not in (ROOT / name).read_text("utf-8").lower(), name
    compose = (ROOT / "deploy" / "compose.console.yaml").read_text("utf-8")
    ports = [line.strip() for line in compose.splitlines() if '"' in line and ":8100" in line]
    assert ports and all(line.strip('- "').startswith("127.0.0.1:") for line in ports)
