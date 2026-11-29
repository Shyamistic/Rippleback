"""A host process for the simulation World: repair and receipts behind the control API.

`python -m rippleback.repair.host` builds the `World` of `repair.sim` (the real `GatewayCore`, the
store, the outbox and the mock bank, all in memory), plays one finance scenario on it, attaches a
`RepairService` and serves the gateway's control API on a port. The ops MCP endpoint's simulation
backend calls that API; `RB_OPS_BACKEND=gateway` will call the real gateway's with the same routes.

The scenario is fixture inc_0007's cascade, made a little larger. Agent `vendor-master` changes
vendor V1's bank account to an account that is not the vendor's (fault family F05, a schema-valid
edit). `payments` then pays three V1 invoices to it and `reconciler-reporter` books each payment.
One V2 invoice is the clean lane. Two payouts have already left the bank when the repair starts and
one is still held. Nothing here is the real gateway, Postgres, a model, a container network or the
real monitor: it is a simulation, and every label that reaches a judge says so.

On top of the control API the host serves the incident reads the console API describes, under the
same `/control/v1` prefix and the same bearer token: the incident list, one incident, its damage
graph, its receipt, and its export bundle.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hmac
import logging
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final

import uvicorn
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from rippleback.closure import closure
from rippleback.gateway.control_api import PREFIX, ControlAPI
from rippleback.gateway.net import NetPolicy
from rippleback.receipt.builder import Bundle
from rippleback.receipt.twin import TwinState

from .cascade import EVIL_ACCOUNT, bank_change, pay_invoice, seed_finance
from .executor import effect_states, incident_epoch
from .model import Incident
from .planner import plan, preview
from .runtime import Program, Session
from .service import RepairService
from .sim import World

__all__ = ["AGENT_IDS", "SCENARIO", "SimHost", "main"]

logger = logging.getLogger("rippleback.repair.host")

FAULT_AGENT: Final = "vendor-master"
AGENT_IDS: Final = (FAULT_AGENT, "payments", "reconciler-reporter")
FAULT_VENDOR: Final = "V1"
INVOICES: Final = {"INV1": "V1", "INV2": "V1", "INV3": "V1", "INV4": "V2"}
SCENARIO: Final = (
    "Simulated fault F05: agent vendor-master changed vendor V1's bank account to ACC-EVIL, a "
    "schema-valid edit. payments then paid INV1, INV2 and INV3 to it and reconciler-reporter "
    "booked each payment. INV4 belongs to vendor V2 and is unaffected. The payouts for INV1 and "
    "INV2 have left the bank; the one for INV3 is still held."
)


def reconcile_invoice(number: str) -> Program:
    """Read the payment and book the balanced ledger entry. After a rollback removed the payment
    there is nothing to book, and the task ends without writing."""

    async def program(s: Session) -> None:
        payment = await s.call("store.get", key=f"payment:PMT-{number}")
        if "record" not in payment.data:
            return
        amount = payment.data["record"]["amount_minor"]
        await s.call(
            "store.create",
            table="ledger_entry",
            value={
                "entry_id": f"LE-{number}",
                "payment_key": f"PMT-{number}",
                "debit_minor": amount,
                "credit_minor": amount,
            },
        )

    return program


async def play(world: World, *, faulty: bool) -> str | None:
    """Seed the finance records and run the scenario; the version the fault wrote, if it ran."""
    seed_finance(world, INVOICES)
    root: str | None = None
    if faulty:
        fault = await world.run_task(
            FAULT_AGENT, "vendor_master", bank_change(FAULT_VENDOR, EVIL_ACCOUNT)
        )
        root = next(
            str(e["payload"]["version"])  # type: ignore[index]
            for e in world.ledger.events()
            if e["kind"] == "write" and e["task_id"] == fault.task_id
        )

    async def settle(number: str) -> None:
        await world.run_task("payments", "payments", pay_invoice(number, INVOICES[number]))
        await world.run_task("reconciler-reporter", "reconciler", reconcile_invoice(number))

    await settle("INV1")
    await settle("INV2")
    world.clock.advance(120)  # the hold windows of the first two payouts end
    await world.release_due()
    await settle("INV4")
    await settle("INV3")
    return root


async def fault_free_twin() -> TwinState:
    """The same scenario without the fault, on a fresh World: what check 8 compares with."""
    from harness.twin import gateway_twin  # imported here: it pulls in the agents' fake gateway

    async def build(world: World) -> None:
        await play(world, faulty=False)

    return await gateway_twin(build, run_id="sim-twin")


class SimRepairService(RepairService):
    """The repair service of the simulation. Only a rollback of the agent that made the fault is
    compared with the fault-free twin: for any other agent the repaired state differs from the
    twin on purpose, because that agent's own work is undone too."""

    def __init__(self, world: World, *, twin: TwinState) -> None:
        async def fault_free() -> TwinState:
            return twin

        super().__init__(world, twin=fault_free)
        self._fault_free = fault_free

    def _is_fault_origin(self, incident: Incident) -> bool:
        runs = self.world.book.runs
        tasks = [root.split(":", 1)[1] for root in incident.roots if root.startswith("task:")]
        return bool(tasks) and all(runs[t].agent_id == FAULT_AGENT for t in tasks if t in runs)

    async def _finish(self, incident: Incident, repaired: Any) -> dict[str, Any]:  # noqa: ANN401
        self._twin = self._fault_free if self._is_fault_origin(incident) else None
        try:
            return await super()._finish(incident, repaired)
        finally:
            self._twin = self._fault_free


@dataclass
class SimHost:
    """The World, its repair service and the control API application over them."""

    world: World
    service: SimRepairService
    token: str
    twin: TwinState
    root: str

    @classmethod
    @asynccontextmanager
    async def open(cls, token: str, *, twin: TwinState | None = None) -> AsyncIterator[SimHost]:
        twin = twin or await fault_free_twin()
        async with World.open() as world:
            root = await play(world, faulty=True)
            assert root is not None
            service = SimRepairService(world, twin=twin)
            yield cls(world, service, token, twin, root)

    def app(self) -> ASGIApp:
        """The control API with the incident reads, behind the bearer token."""
        api = ControlAPI(self.world.core, NetPolicy(frozenset(), frozenset(), False), self.token)
        api.repair = self.service
        return _WithIncidentReads(api, self)

    # ----- incident reads ----------------------------------------------------------------------

    def _incident(self, incident_id: str) -> Incident | None:
        return self.service.incidents.get(incident_id)

    def _plan(self, incident: Incident) -> Any:  # noqa: ANN401
        """The plan as it stands now, over the closure below the incident's repair epoch."""
        epoch = incident_epoch(self.world, incident.incident_id)
        view = self.world.view(below_epoch=epoch)
        roots = [*incident.roots, *self.service._extension_roots(incident.incident_id)]
        damage = closure(roots, view)
        rplan = plan(
            damage,
            view,
            incident,
            effect_states=effect_states(self.world, damage),
            cancel_root_tasks=incident.incident_id in self.service.cancel_roots,
        )
        return damage, view, rplan

    def pending_steps(self, incident: Incident) -> list[str]:
        """Targets of the plan's gated steps that no granted approval covers yet."""
        _, _, rplan = self._plan(incident)
        granted = [
            a
            for a in self.world.core.approvals.for_incident(incident.incident_id)
            if a.decision == "granted" and a.damage_set_hash == rplan.damage_set_hash
        ]
        if any(a.scope == "plan" for a in granted):
            return []
        covered = {a.target for a in granted if a.scope == "open_item"}
        return [s.target for s in rplan.steps if s.needs_approval and s.target not in covered]

    def status(self, incident: Incident) -> str:
        bundle = self.service.bundles.get(incident.incident_id)
        if bundle is None:
            fenced = incident.incident_id in self.world.core.containment.fences.fences
            return "fenced" if fenced else "open"
        return "awaiting_approval" if self.pending_steps(incident) else "repaired"

    def describe(self, incident: Incident) -> dict[str, Any]:
        bundle = self.service.bundles.get(incident.incident_id)
        body: dict[str, Any] = {
            "incident_id": incident.incident_id,
            "roots": [{"ref": root} for root in incident.roots],
            "status": self.status(incident),
            "log_range": {"from_seq": incident.log_range[0], "to_seq": incident.log_range[1]},
            "pending_approval": self.pending_steps(incident),
            "receipt_available": bundle is not None,
        }
        if incident.incident_id.endswith("-agent-only"):
            body["mode"] = "agent_only"
        if bundle is not None:
            body["stopwatch"] = bundle.receipt.get("stopwatch")
            body["counts"] = bundle.receipt.get("counts")
        else:
            _, _, rplan = self._plan(incident)
            body["counts"] = {"damage_set": rplan.strategy_plan.preview["damage_set"]}
        return body

    def graph(self, incident: Incident) -> dict[str, Any]:
        damage, _, rplan = self._plan(incident)
        nodes = [
            {
                "ref": m.ref,
                "kind": m.ref.split(":", 1)[0],
                "rule": m.rule,
                "via": None
                if m.via is None
                else {"from": m.via.from_ref, "event_seq": m.via.event_seq},
                "tainted": True,
                "fault_only": m.fault_only,
            }
            for m in damage.members
        ]
        edges = [
            {"from": m.via.from_ref, "to": m.ref, "rule": m.rule, "event_seq": m.via.event_seq}
            for m in damage.members
            if m.via is not None
        ]
        head = self.world.ledger.head
        return {
            "incident_id": incident.incident_id,
            "roots": list(damage.roots),
            "nodes": nodes,
            "edges": edges,
            "preview": preview(rplan)["counts"],
            "members_total": len(damage),
            "damage_set_hash": damage.damage_set_hash,
            "as_of_seq": head.seq if head else 0,
        }

    def export(self, bundle: Bundle) -> dict[str, Any]:
        """The bundle ZIP, base64, with the keys a verifier pins and whether it holds a twin."""
        with TemporaryDirectory() as folder:
            path = bundle.write(Path(folder) / "bundle.zip")
            raw = path.read_bytes()
        return {
            "incident_id": bundle.incident_id,
            "bundle_zip_b64": base64.b64encode(raw).decode("ascii"),
            "public_key": bundle.public_key,
            "witness_public_key": bundle.witness_public_key,
            "has_twin": "twin/twin_state.jsonl" in bundle.files,
        }


Handler = Callable[[Request, SimHost], Awaitable[JSONResponse]]


class _WithIncidentReads:
    """ASGI wrapper: the incident reads first, everything else to the control API."""

    def __init__(self, api: ControlAPI, host: SimHost) -> None:
        self._api, self._host = api, host
        self._token = host.token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path", ""))
        if (
            scope["type"] == "http"
            and scope["method"] == "GET"
            and path.startswith(f"{PREFIX}/incidents")
        ):
            rest = path[len(f"{PREFIX}/incidents") :].strip("/").split("/")
            handler = self._route(rest)
            if handler is not None:
                request = Request(scope, receive)
                if not self._authorized(request):
                    response = JSONResponse(
                        {"error": "unauthorized", "message": "control credential required"}, 401
                    )
                else:
                    response = await handler(request, self._host)
                await response(scope, receive, send)
                return
        await self._api(scope, receive, send)

    def _authorized(self, request: Request) -> bool:
        header = request.headers.get("authorization", "")
        presented = header.removeprefix("Bearer ").strip().encode("utf-8")
        return hmac.compare_digest(presented, self._token)

    @staticmethod
    def _route(rest: list[str]) -> Handler | None:
        if rest == [""]:
            return _list
        if len(rest) == 1:
            return _show
        if len(rest) == 2 and rest[1] in _READS:
            return _READS[rest[1]]
        return None


def _missing(incident_id: str) -> JSONResponse:
    return JSONResponse({"error": "not_found", "message": f"no incident {incident_id}"}, 404)


async def _list(request: Request, host: SimHost) -> JSONResponse:
    items = [host.describe(i) for i in host.service.incidents.values()]
    items.sort(key=lambda item: item["log_range"]["to_seq"], reverse=True)
    return JSONResponse({"incidents": items})


async def _show(request: Request, host: SimHost) -> JSONResponse:
    incident_id = request.url.path.rsplit("/", 1)[-1]
    incident = host._incident(incident_id)
    return _missing(incident_id) if incident is None else JSONResponse(host.describe(incident))


def _incident_read(
    read: Callable[[SimHost, Incident], dict[str, Any] | None],
) -> Handler:
    async def handler(request: Request, host: SimHost) -> JSONResponse:
        incident_id = request.url.path.rsplit("/", 2)[-2]
        incident = host._incident(incident_id)
        if incident is None:
            return _missing(incident_id)
        body = read(host, incident)
        if body is None:
            return JSONResponse(
                {"error": "not_found", "message": f"incident {incident_id} has no receipt yet"},
                404,
            )
        return JSONResponse(body)

    return handler


def _receipt(host: SimHost, incident: Incident) -> dict[str, Any] | None:
    bundle = host.service.bundles.get(incident.incident_id)
    return None if bundle is None else dict(bundle.receipt)


def _bundle(host: SimHost, incident: Incident) -> dict[str, Any] | None:
    bundle = host.service.bundles.get(incident.incident_id)
    return None if bundle is None else host.export(bundle)


_READS: Final[dict[str, Handler]] = {
    "graph": _incident_read(lambda host, incident: host.graph(incident)),
    "receipt": _incident_read(_receipt),
    "bundle": _incident_read(_bundle),
}


def serve_forever(host: str, port: int, token: str) -> None:
    async def run() -> None:
        async with SimHost.open(token) as sim:
            server = uvicorn.Server(
                uvicorn.Config(sim.app(), host=host, port=port, log_level="warning")
            )
            logger.info("simulation host serving the control API on %s:%s", host, port)
            await server.serve()

    asyncio.run(run())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m rippleback.repair.host",
        description="Serve the gateway control API over the repair simulation World.",
    )
    parser.add_argument("--host", default=os.environ.get("RB_SIM_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("RB_SIM_PORT", "8081")))
    args = parser.parse_args(argv)
    token = os.environ.get("RB_CONTROL_TOKEN", "").strip()
    if not token:
        print("rippleback.repair.host: RB_CONTROL_TOKEN is not set.", file=sys.stderr)
        return 2
    logging.basicConfig(level="INFO", format="%(message)s", stream=sys.stdout)
    serve_forever(args.host, args.port, token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
