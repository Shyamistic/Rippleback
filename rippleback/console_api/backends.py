"""What the console reads: the real stack's control API, or the simulation host as a fallback.

Both give the console service the same four things: a `ControlClient` for the control API
(`/control/v1`), the ledger's events from a sequence number, the ledger head, and the comparison
of repair strategies. The gateway backend can show everything the control API serves. The
simulation backend runs the host of `rippleback.repair.host` in this process, raises the stand-in
alert that starts the incident, and can fork the scenario to execute B1 and B2.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Final, Protocol

import httpx2

from rippleback.contain.rooted import agent_roots
from rippleback.gateway.action_log import summarize
from rippleback.receipt.twin import TwinState

from .config import ConsoleConfig
from .control import ControlClient

__all__ = ["FAULT_AGENT", "INCIDENT_ID", "Backend", "GatewayBackend", "SimBackend", "open_backend"]

FAULT_AGENT: Final = "vendor-master"
INCIDENT_ID: Final = (
    f"rollback-{FAULT_AGENT}"  # the id `rollback_agent` gives this agent's incident
)
GATEWAY_NOTE: Final = "the real stack: the gateway's control API and ledger"
SIM_NOTE: Final = (
    "SIMULATION: the repair World of rippleback.repair (the real gateway core, closure, fence, "
    "repair and receipt code, in memory, with a mock bank). It is not the real stack, a database, "
    "a model or the real monitor; the alert is a stand-in scanner's."
)


class Backend(Protocol):
    name: str
    note: str
    control: ControlClient
    comparison_available: bool

    async def events(self, since_seq: int, limit: int) -> list[dict[str, Any]]: ...

    async def head(self) -> tuple[int, str]: ...

    async def alerts(self) -> list[dict[str, Any]]: ...

    async def compare(self, agent_id: str) -> list[dict[str, Any]]: ...


class GatewayBackend:
    """The real stack. Events are the control API's action log: one line each, no payload bodies."""

    name = "gateway"
    note = GATEWAY_NOTE
    comparison_available = False  # the real stack cannot fork its PostgreSQL ledger (R5b)

    def __init__(self, control: ControlClient) -> None:
        self.control = control

    async def events(self, since_seq: int, limit: int) -> list[dict[str, Any]]:
        page = await self.control.get("/events", since_seq=since_seq, limit=min(limit, 100))
        return [dict(item) for item in page.get("items", [])]

    async def head(self) -> tuple[int, str]:
        ledger = (await self.control.get("/health")).get("ledger", {})
        return int(ledger.get("head_seq") or 0), str(ledger.get("head_hash") or "")

    async def alerts(self) -> list[dict[str, Any]]:
        page = await self.control.get("/events", kind="alert", limit=100)
        return [
            {**item, "incident_id": None, "root_candidates": list(item.get("reads") or [])}
            for item in page.get("items", [])
        ]

    async def compare(self, agent_id: str) -> list[dict[str, Any]]:
        return []


class SimBackend:
    """The simulation host, in this process, plus the strategy forks."""

    name = "simulation"
    note = SIM_NOTE
    comparison_available = True

    def __init__(self, sim: Any, control: ControlClient, token: str) -> None:  # noqa: ANN401
        self.sim, self.control, self._token = sim, control, token

    async def events(self, since_seq: int, limit: int) -> list[dict[str, Any]]:
        ledger = self.sim.world.ledger
        head = ledger.head
        if head is None or since_seq > head.seq:
            return []
        out: list[dict[str, Any]] = []
        for event in ledger.events(since_seq, min(head.seq, since_seq + limit - 1)):
            out.append({**event, "summary": summarize(event)["summary"]})
        return out

    async def head(self) -> tuple[int, str]:
        head = self.sim.world.ledger.head
        return (head.seq, head.hash) if head else (0, "")

    async def alerts(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for event in self.sim.world.ledger.events():
            if event["kind"] != "alert":
                continue
            payload = event["payload"]
            signal = (payload.get("signals") or [{}])[0]
            out.append(
                {
                    "seq": event["seq"],
                    "ts": event["ts"],
                    "summary": summarize(event)["summary"],
                    "incident_id": payload.get("incident_id"),
                    "alert_id": payload.get("alert_id"),
                    "detector": signal.get("detector"),
                    "strength": signal.get("strength"),
                    "detail": signal.get("detail"),
                    "root_candidates": [c["ref"] for c in payload.get("root_candidates", [])],
                }
            )
        return out

    async def compare(self, agent_id: str) -> list[dict[str, Any]]:
        from .compare import compare

        twin: TwinState = self.sim.twin
        return await compare(twin, agent_id, self._token)

    async def raise_alert(self) -> None:
        """The stand-in scanner notices the bank-account change: it opens the incident and
        appends the alert that names the fault's version as the root (stopwatch point D00-28)."""
        world, service = self.sim.world, self.sim.service
        service.open_incident(INCIDENT_ID, tuple(agent_roots(world.view(), FAULT_AGENT)))
        await world.raise_alert(
            INCIDENT_ID,
            (self.sim.root,),
            detector="stand-in scanner (simulation)",
            detail="a vendor's bank account was changed to an account that is not the vendor's",
        )


@asynccontextmanager
async def open_backend(config: ConsoleConfig) -> AsyncIterator[Backend]:
    token = config.control_token or "console-local-token"
    async with AsyncExitStack() as stack:
        if config.backend == "gateway":
            client = httpx2.AsyncClient(
                base_url=config.control_url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=10.0,
            )
            await stack.enter_async_context(client)
            yield GatewayBackend(ControlClient(client))
            return
        from rippleback.repair.host import SimHost

        sim = await stack.enter_async_context(SimHost.open(token))
        transport = httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000))
        client = httpx2.AsyncClient(
            transport=transport,
            base_url="http://simulation-host",
            headers={"Authorization": f"Bearer {token}"},
        )
        await stack.enter_async_context(client)
        backend = SimBackend(sim, ControlClient(client), token)
        await backend.raise_alert()
        yield backend
