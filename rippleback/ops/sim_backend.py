"""The simulation backend: the demo slice plus the repair loop on a simulated World.

The 13 tools of the demo slice keep their behaviour. On top of them this backend serves the
Kill Switch tools that need repair: `rollback_agent`, `approve_repair`, `execute_repair`,
`get_receipt`, `verify_receipt`, `list_incidents` and `get_incident`, and `get_damage_graph` for an
incident. They run the real closure, fence, repair and receipt code of `rippleback.repair` on the
`World` of `repair.sim` (the real `GatewayCore` and store, in memory), reached through the same
control-API routes the real gateway serves (`rippleback.repair.host`), and `verify_receipt` runs the
independent `rb-verify` on the exported bundle. Nothing here is the real gateway, a database, a
model or the real monitor, and every label a judge reads says so (build rule: honesty).

By default the host runs inside this process and is called in-process. With `RB_SIM_CONTROL_URL` the
backend calls a separate host process (`python -m rippleback.repair.host`) with `RB_CONTROL_TOKEN`.
`reset_demo_data` rebuilds the repair world as well as the slice. The simulation host lives in one
supervisor task, because its gateway runs a task group that must open and close in the same task.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import logging
import os
import secrets
import sys
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Final

import anyio
import httpx2

from rippleback.receipt.twin import TwinState
from rippleback.repair.host import AGENT_IDS, SCENARIO, SimHost, fault_free_twin

from .backend import RollbackRequest
from .clock import Clock
from .config import OpsConfig
from .envelope import ErrorCode, JsonObject, OpsError, backend_restarting, invalid_input, not_found
from .gateway_backend import Upstream
from .jobs import AWAITING_APPROVAL, JobWork, ProgressFn
from .pagination import SeqPage, Window
from .slice.backend import CAPABILITIES as SLICE_CAPABILITIES
from .slice.backend import SliceBackend

logger = logging.getLogger("rippleback.ops.simulation")

CONTROL: Final = "/control/v1"
CAPABILITIES: Final = SLICE_CAPABILITIES | frozenset(
    {
        "rollback_agent",
        "approve_repair",
        "execute_repair",
        "get_receipt",
        "verify_receipt",
        "list_incidents",
        "get_incident",
    }
)
AGENT_HINT: Final = (
    "The repair simulation has the agents " + ", ".join(AGENT_IDS) + "; call get_system_health "
    "for the scenario."
)
INCIDENT_HINT: Final = "Call list_incidents for the current incident ids."
APPROVAL_PENDING: Final = (
    "This incident still has items awaiting approval; call approve_repair first."
)
POLL_S: Final = 0.1
VERIFY_TIMEOUT_S: Final = 6.0
DETAIL_CHARS: Final = 300
STARTUP_TIMEOUT_S: Final = 90.0
FOLLOW_UP: Final = (
    "The plan is applied except the steps that need a human. Call approve_repair with this "
    "incident_id, then execute_repair, then get_receipt and verify_receipt."
)


def _objects(body: Mapping[str, Any], key: str) -> list[JsonObject]:
    values = body.get(key, [])
    return [v for v in values if isinstance(v, dict)] if isinstance(values, list) else []


class SimulationBackend(SliceBackend):
    """`RB_OPS_BACKEND=simulation`."""

    simulation_note = (
        "THIS ENDPOINT IS A SIMULATION. Four scripted agents run through an in-process stand-in "
        "for the gateway, and the alerts come from a stand-in document scanner, not the real "
        "monitor. The repair tools run the real closure, fence, repair and receipt code on a "
        "separate simulated world with the agents vendor-master, payments and "
        "reconciler-reporter; reset_demo_data restores it. The real gateway, database, monitor "
        "and models are not connected."
    )

    def __init__(
        self,
        config: OpsConfig,
        *,
        clock: Clock | None = None,
        control_transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(config.slice, clock=clock)
        self._config = config
        self._control_transport = control_transport
        self._control: Upstream | None = None
        self._twin: TwinState | None = None
        self._sim_ready: anyio.Event | None = None
        self._sim_request: anyio.Event | None = None
        self._sim_epoch = 0

    def capabilities(self) -> frozenset[str]:
        return CAPABILITIES

    # ----- lifecycle: one supervisor task owns the simulated World ----------------------------

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        async with super().running():
            assert self._group is not None
            self._sim_ready = anyio.Event()
            self._group.start_soon(self._supervise, self._sim_ready)
            with anyio.fail_after(STARTUP_TIMEOUT_S):
                await self._sim_ready.wait()
            yield

    async def _supervise(self, ready: anyio.Event) -> None:
        timeout = self._config.upstream_timeout_s
        if self._config.sim_control_url:
            token = self._config.gateway_control_token
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            async with httpx2.AsyncClient(
                base_url=self._config.sim_control_url,
                headers=headers,
                transport=self._control_transport,
                timeout=timeout,
            ) as client:
                self._control = Upstream(client, timeout, "simulation host")
                ready.set()
                await anyio.sleep_forever()
            return
        self._twin = await fault_free_twin()
        while True:
            token = secrets.token_hex(16)
            request = self._sim_request = anyio.Event()
            async with AsyncExitStack() as stack:
                sim = await stack.enter_async_context(SimHost.open(token, twin=self._twin))
                transport = httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000))
                client = await stack.enter_async_context(
                    httpx2.AsyncClient(
                        base_url="http://simulation-host",
                        headers={"Authorization": f"Bearer {token}"},
                        transport=transport,
                        timeout=timeout,
                    )
                )
                self._control = Upstream(client, timeout, "simulation host")
                self._sim_epoch += 1
                ready.set()
                await request.wait()
                self._control = None

    async def _rebuild(self, progress: ProgressFn) -> JsonObject:
        counts = await super()._rebuild(progress)
        if self._sim_ready is not None and self._sim_ready.is_set():
            await self._reset_simulation(progress)
        return counts

    async def _reset_simulation(self, progress: ProgressFn) -> None:
        if self._config.sim_control_url:
            return  # an external host process is reset by restarting it
        progress("Rebuilding the repair simulation.")
        epoch, request = self._sim_epoch, self._sim_request
        if request is None:
            return
        request.set()
        with anyio.fail_after(STARTUP_TIMEOUT_S):
            while self._sim_epoch == epoch:
                await anyio.sleep(0.02)

    # ----- calling the host ---------------------------------------------------------------------

    def _sim(self) -> Upstream:
        if self._control is None:
            raise backend_restarting()
        return self._control

    async def _call(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[int, JsonObject]:
        return await self._sim().call(method, f"{CONTROL}{path}", body=body, params=params)

    async def _agent_ids(self) -> list[str]:
        _, body = await self._call("GET", "/agents")
        return [str(a["agent_id"]) for a in _objects(body, "agents") if "agent_id" in a]

    async def _incident_body(self, incident_id: str) -> JsonObject:
        status, body = await self._call("GET", f"/incidents/{incident_id}")
        if status == 404:
            raise not_found("incident", incident_id, INCIDENT_HINT)
        if status != 200:
            raise backend_restarting()
        return body

    async def _follow(
        self, job_id: str, progress: ProgressFn, *, settled: frozenset[str]
    ) -> JsonObject:
        """Poll a host job until it reaches one of the `settled` statuses."""
        while True:
            status, job = await self._call("GET", f"/jobs/{job_id}")
            if status != 200:
                raise backend_restarting()
            state = str(job.get("status"))
            if state == "error":
                error = job.get("error")
                kind = error.get("code") if isinstance(error, dict) else "error"
                raise OpsError(
                    ErrorCode.CONFLICT,
                    f"The simulated repair stopped with an error ({kind}); call reset_demo_data "
                    "to restore the scenario.",
                )
            if state in settled:
                return job
            line = job.get("progress")
            if isinstance(line, str) and line:
                progress(line)
            await anyio.sleep(POLL_S)

    # ----- health --------------------------------------------------------------------------------

    async def get_system_health(self) -> JsonObject:
        health = await super().get_system_health()
        _, body = await self._call("GET", "/incidents")
        incidents = _objects(body, "incidents")
        open_now = [i for i in incidents if i.get("status") != "repaired"]
        health["incidents_open"] = len(open_now)
        health["repair_simulation"] = {
            "agents": list(AGENT_IDS),
            "scenario": SCENARIO,
            "incidents": len(incidents),
            "how_to_start": (
                "Call rollback_agent with agent_id 'vendor-master' (default mode damage_set), then "
                "approve_repair, execute_repair, get_receipt and verify_receipt. mode "
                "'agent_only' shows the naive undo. reset_demo_data restores the scenario."
            ),
        }
        health["backend_detail"] = (
            f"{self.detail}; repair tools run on a separate simulated World (in-memory gateway, "
            "store, outbox and mock bank) with the real closure, fence, repair and receipt code"
        )
        return health

    # ----- incidents -------------------------------------------------------------------------

    @staticmethod
    def _summary(incident: Mapping[str, Any]) -> JsonObject:
        body: JsonObject = {
            "incident_id": incident.get("incident_id"),
            "roots": [root.get("ref") for root in _objects(incident, "roots")],
            "status": incident.get("status"),
            "stopwatch": incident.get("stopwatch"),
            "counts": incident.get("counts"),
        }
        if incident.get("mode") == "agent_only":
            body["mode"] = "agent_only"
        if incident.get("pending_approval"):
            body["pending_approval"] = incident["pending_approval"]
        return body

    async def list_incidents(self, window: Window) -> SeqPage:
        _, body = await self._call("GET", "/incidents")
        ordered: list[tuple[int, JsonObject]] = []
        for incident in _objects(body, "incidents"):
            log_range = incident.get("log_range")
            seq = log_range.get("to_seq") if isinstance(log_range, dict) else None
            ordered.append((seq if isinstance(seq, int) else 0, self._summary(incident)))
        ordered.sort(key=lambda pair: pair[0], reverse=True)
        kept = [p for p in ordered if window.before_seq is None or p[0] < window.before_seq]
        return SeqPage(items=kept[: window.limit], has_more=len(kept) > window.limit)

    async def get_incident(self, incident_id: str) -> JsonObject:
        return self._summary(await self._incident_body(incident_id))

    async def get_damage_graph(self, incident_id: str | None, roots: tuple[str, ...]) -> JsonObject:
        if incident_id is None:
            return await super().get_damage_graph(None, roots)
        await self._incident_body(incident_id)
        status, graph = await self._call("GET", f"/incidents/{incident_id}/graph")
        if status != 200:
            raise backend_restarting()
        return graph

    # ----- rollback, approval, execution ---------------------------------------------------

    async def rollback_agent(self, request: RollbackRequest) -> JobWork:
        if request.agent_id not in await self._agent_ids():
            raise not_found("agent", request.agent_id, AGENT_HINT)
        mode = "sound" if request.mode == "damage_set" else "agent_only"

        async def work(progress: ProgressFn) -> JsonObject:
            progress("Computing the damage set and repairing it in the simulation.")
            status, started = await self._call(
                "POST", f"/agents/{request.agent_id}/rollback", body={"mode": mode}
            )
            if status != 202:
                raise backend_restarting()
            settled = frozenset({"done", AWAITING_APPROVAL})
            job = await self._follow(str(started["job_id"]), progress, settled=settled)
            result = self._result(job, request.mode)
            if request.mode == "agent_only":
                progress(
                    "Only the agent's own writes were undone; wrong_records_left counts what "
                    "still differs from the fault-free run."
                )
                return result
            if result["status"] == AWAITING_APPROVAL and request.auto_approve:
                progress("Approving the plan as asked (auto_approve).")
                incident_id = str(result["incident_id"])
                await self._approve(incident_id, None, "auto-approve")
                result = await self._execute(incident_id, progress)
            elif result["status"] == AWAITING_APPROVAL:
                progress(FOLLOW_UP)
            return result

        return work

    def _result(self, job: Mapping[str, Any], mode: str) -> JsonObject:
        raw = job.get("result")
        result = dict(raw) if isinstance(raw, dict) else {}
        result["mode"] = mode
        if mode == "damage_set":
            waiting = [i for i in result.get("open_items", []) if i.get("approval") == "pending"]
            result["status"] = AWAITING_APPROVAL if waiting else "repaired"
            if result.get("noop"):
                result["note"] = (
                    "Nothing was left to repair for this agent; call reset_demo_data to restore "
                    "the scenario."
                )
        return result

    async def _approve(
        self, incident_id: str, steps: tuple[str, ...] | None, approved_by: str
    ) -> None:
        bodies: list[JsonObject] = (
            [{"approved_by": approved_by}]
            if steps is None
            else [
                {"approved_by": approved_by, "scope": "open_item", "target": step} for step in steps
            ]
        )
        for body in bodies:
            status, answer = await self._call(
                "POST", f"/incidents/{incident_id}/approve", body=body
            )
            if status == 404:
                raise not_found("incident", incident_id, INCIDENT_HINT)
            if status == 409:
                raise OpsError(ErrorCode.CONFLICT, "That incident has no plan to approve yet.")
            if status not in (200, 201):
                raise invalid_input("The simulation refused that approval; check the step ids.")
            logger.info("approval recorded for %s: %s", incident_id, answer.get("status"))

    async def approve_repair(
        self, incident_id: str, steps: tuple[str, ...] | None, approved_by: str
    ) -> JsonObject:
        incident = await self._incident_body(incident_id)
        if incident.get("mode") == "agent_only":
            raise OpsError(
                ErrorCode.CONFLICT,
                "That incident is the agent-only comparison and has no repair plan to approve. "
                "Call rollback_agent with mode damage_set.",
            )
        pending = [str(t) for t in incident.get("pending_approval", [])]
        if steps is not None:
            unknown = [s for s in steps if s not in pending]
            if unknown:
                raise invalid_input(
                    "A listed step is not waiting for approval; the steps that wait are "
                    + (", ".join(pending) or "none")
                    + "."
                )
        await self._approve(incident_id, steps, approved_by)
        left = [
            str(t) for t in (await self._incident_body(incident_id)).get("pending_approval", [])
        ]
        return {"incident_id": incident_id, "status": "approved", "pending_items": len(left)}

    async def execute_repair(self, incident_id: str) -> JobWork:
        incident = await self._incident_body(incident_id)
        if incident.get("mode") == "agent_only":
            raise OpsError(
                ErrorCode.CONFLICT,
                "That incident is the agent-only comparison and has no repair to execute. Call "
                "rollback_agent with mode damage_set.",
            )
        if incident.get("pending_approval"):
            raise OpsError(ErrorCode.CONFLICT, APPROVAL_PENDING)

        async def work(progress: ProgressFn) -> JsonObject:
            return await self._execute(incident_id, progress)

        return work

    async def _execute(self, incident_id: str, progress: ProgressFn) -> JsonObject:
        progress("Executing the approved repair in the simulation.")
        status, started = await self._call("POST", f"/incidents/{incident_id}/execute", body={})
        if status != 202:
            raise backend_restarting()
        job = await self._follow(str(started["job_id"]), progress, settled=frozenset({"done"}))
        result = self._result(job, "damage_set")
        result.pop("mode", None)
        if result.get("noop"):
            result["note"] = "This incident was already repaired; nothing was done."
        return result

    # ----- receipt and verification ------------------------------------------------------------

    async def get_receipt(self, incident_id: str) -> JsonObject:
        await self._incident_body(incident_id)
        status, receipt = await self._call("GET", f"/incidents/{incident_id}/receipt")
        if status == 404:
            raise not_found(
                "receipt",
                incident_id,
                "The incident has no receipt yet; run rollback_agent or execute_repair first.",
            )
        if status != 200:
            raise backend_restarting()
        return receipt

    async def verify_receipt(self, incident_id: str) -> JsonObject:
        verifier = _verifier_command()
        if verifier is None:
            raise OpsError(
                ErrorCode.UNSUPPORTED,
                "The independent verifier (rb-verify) is not installed in this deployment.",
            )
        await self._incident_body(incident_id)
        status, bundle = await self._call("GET", f"/incidents/{incident_id}/bundle")
        if status == 404:
            raise not_found(
                "receipt",
                incident_id,
                "The incident has no receipt yet; run rollback_agent or execute_repair first.",
            )
        if status != 200:
            raise backend_restarting()
        report = await _run_verifier(bundle, verifier)
        checks = [
            {
                "id": check.get("id"),
                "name": check.get("name"),
                "result": check.get("result"),
                "detail": str(check.get("detail", ""))[:DETAIL_CHARS],
            }
            for check in _objects(report, "checks")
        ]
        verdict = "pass" if report.get("verdict") == "pass" else "fail"
        return {
            "incident_id": incident_id,
            "verdict": verdict,
            "checks": checks,
            "verifier": "rb-verify, the independent checker, run on this incident's export bundle",
            "ran_on": "simulation: the bundle comes from the simulated World",
        }


def _verifier_command() -> list[str] | None:
    """The command that starts `rb-verify`, or None when this deployment has no verifier.

    RB_VERIFY_BIN names a separate `rb-verify` executable, such as the one `make setup` builds in
    verify/.venv, which keeps the verifier out of Rippleback's environment. Without it, the
    verifier must be installed beside this interpreter, as it is in the ops image."""
    configured = os.environ.get("RB_VERIFY_BIN", "").strip()
    if configured:
        return [configured]
    if importlib.util.find_spec("rb_verify") is None:
        return None
    return [sys.executable, "-m", "rb_verify.cli"]


async def _run_verifier(bundle: Mapping[str, Any], verifier: list[str]) -> JsonObject:
    """Run `rb-verify` on the exported bundle in a child process and read its JSON report."""
    with tempfile.TemporaryDirectory(prefix="rb-verify-") as folder:
        archive, report_path = Path(folder) / "bundle.zip", Path(folder) / "report.json"
        archive.write_bytes(base64.b64decode(str(bundle["bundle_zip_b64"])))
        command = [
            *verifier,
            str(archive),
            "--pubkey",
            str(bundle["public_key"]),
            "--witness-pubkey",
            str(bundle["witness_public_key"]),
            "--json",
            str(report_path),
        ]
        if bundle.get("has_twin"):
            command.append("--twin")
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), VERIFY_TIMEOUT_S)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise backend_restarting() from None
        if not report_path.exists():
            logger.error("rb-verify wrote no report: %s", stderr.decode("utf-8", "replace")[:300])
            raise backend_restarting()
        loaded = json.loads(report_path.read_text("utf-8"))
        return loaded if isinstance(loaded, dict) else {}
