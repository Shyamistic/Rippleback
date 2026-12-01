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

import logging
import secrets
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Final

import anyio
import httpx2

from rippleback.receipt.twin import TwinState
from rippleback.repair.host import AGENT_IDS, SCENARIO, SimHost, fault_free_twin

from .clock import Clock
from .config import OpsConfig
from .envelope import JsonObject, backend_restarting
from .gateway_backend import Upstream
from .jobs import ProgressFn
from .repair_tools import RepairTools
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


class SimulationBackend(RepairTools, SliceBackend):
    """`RB_OPS_BACKEND=simulation`."""

    agent_hint = AGENT_HINT
    ran_on = "simulation: the bundle comes from the simulated World"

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

    async def get_damage_graph(self, incident_id: str | None, roots: tuple[str, ...]) -> JsonObject:
        if incident_id is None:
            return await super().get_damage_graph(None, roots)
        return await self._incident_graph(incident_id)
