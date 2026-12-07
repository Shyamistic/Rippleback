"""R15: the incident reads cost what was appended, not the whole ledger (live bugs 3 and 4).

In process, on the repair simulation's World and the real control API. The reads that grew with the
ledger were the lookup of an incident the service had not seen (it read every event), the alert
lookup (the last 4,000 events), the extension roots of an incident (every event) and a listing
that built the closure of every incident from a full decode of the ledger.
"""

from __future__ import annotations

from typing import Any

import anyio
import httpx2
import pytest

from rippleback.gateway.app import build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.repair.host import SimHost
from rippleback.repair.reads import RepairReads
from rippleback.repair.tail import LedgerTail

TOKEN = "r15-reads-credential"


def _whole_ledger_reads(ledger: Any, calls: list[tuple[int, int | None]]) -> None:
    real = ledger.events

    def spy(from_seq: int = 1, to_seq: int | None = None) -> Any:
        calls.append((from_seq, to_seq))
        return real(from_seq, to_seq)

    ledger.events = spy


def test_looking_up_an_incident_never_reads_the_whole_ledger() -> None:
    async def main() -> None:
        async with SimHost.open(TOKEN) as sim:
            reads = RepairReads(sim.service)
            await sim.world.raise_alert(
                "incident-r15-1", (sim.root,), detector="monitor.invariant", detail="x"
            )
            reads.listing(cheap=True)  # builds the tail once
            calls: list[tuple[int, int | None]] = []
            _whole_ledger_reads(sim.world.ledger, calls)
            assert reads.incident("incident-r15-1") is not None
            assert reads.incident("incident-that-does-not-exist") is None
            assert sim.service._extension_roots("incident-r15-1") == []
            listed = reads.listing(cheap=True)
            assert [i["incident_id"] for i in listed] == ["incident-r15-1"]
            wide = [c for c in calls if c[1] is None or c[1] - c[0] > 600]
            assert wide == [], f"a read covered a wide range of the ledger: {wide}"

    anyio.run(main)


def test_a_listing_builds_no_closure_and_get_incident_stays_exact() -> None:
    async def main() -> None:
        async with SimHost.open(TOKEN) as sim:
            reads = RepairReads(sim.service)
            await sim.world.raise_alert(
                "incident-r15-2", (sim.root,), detector="monitor.invariant", detail="x"
            )
            built: list[int] = []
            real = reads._plan

            def counted(incident: Any) -> Any:
                built.append(1)
                return real(incident)

            reads._plan = counted  # type: ignore[method-assign]
            for _ in range(5):
                first = reads.listing(cheap=True)[0]
            assert built == [], "a listing must not build a plan"
            assert first["status"] == "open" and first["counts"] == {"damage_set": None}
            exact = reads.describe(reads.incident("incident-r15-2"))  # type: ignore[arg-type]
            assert built == [1] and exact["counts"]["damage_set"] > 0
            again = reads.listing(cheap=True)[0]
            assert built == [1]
            assert again["counts"]["damage_set"] == exact["counts"]["damage_set"]

    anyio.run(main)


def test_the_tail_reads_each_event_once_and_skips_what_a_reset_hid() -> None:
    async def main() -> None:
        async with SimHost.open(TOKEN) as sim:
            ledger = sim.world.ledger
            head = ledger.head
            assert head is not None
            floor = {"value": head.seq}
            tail = LedgerTail(ledger, lambda: floor["value"])
            assert tail.recent_alerts() == [] and tail.scanned == head.seq
            calls: list[tuple[int, int | None]] = []
            _whole_ledger_reads(ledger, calls)
            await sim.world.raise_alert(
                "incident-r15-3", (sim.root,), detector="monitor.invariant", detail="x"
            )
            assert [a["payload"]["incident_id"] for a in tail.recent_alerts()] == ["incident-r15-3"]
            assert calls == [(head.seq + 1, head.seq + 1)], calls
            tail.recent_alerts()
            assert len(calls) == 1, "nothing new, nothing read"
            floor["value"] = ledger.head.seq  # type: ignore[union-attr]
            assert tail.recent_alerts() == [], "a reset hides the alerts at or below its floor"

    anyio.run(main)


def _fake_admin() -> Any:
    class Admin:
        floor = 0

        def reset(self, head_seq: int) -> dict[str, Any]:
            self.floor = head_seq
            return {"records_restored": 0}

        def document(self, doc_id: str) -> None:
            return None

        def upload(self, document: Any) -> dict[str, Any]:
            return {}

    return Admin()


def test_a_reset_writes_one_ledger_note_for_each_abandoned_incident() -> None:
    """Live bug 1: the note says which session left the incident, and the reset closes it."""

    async def main() -> None:
        gateway = build_gateway(GatewaySettings(control_token=TOKEN, seed="r15-reset"))
        async with gateway.running():
            ops = gateway.control_api.ops
            ops.admin = _fake_admin()
            ops.on_reset = lambda: None
            transport = httpx2.ASGITransport(app=gateway.asgi, client=("10.30.0.2", 50000))
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://gateway-control:8081",
                headers={"Authorization": f"Bearer {TOKEN}"},
            ) as control:
                reply = await control.post(
                    "/control/v1/reset",
                    json={
                        "abandoned": [
                            {"incident_id": "incident-w14-0007", "session": "ab12cd34"},
                            {"incident_id": "bad id with spaces", "session": "x"},
                            "not an object",
                        ]
                    },
                )
                assert reply.status_code == 202, reply.text
            notes = [
                dict(e["payload"])["signals"][0]  # type: ignore[call-overload]
                for e in gateway.core.ledger.events()
                if e["kind"] == "alert"
            ]
            assert [n["detector"] for n in notes] == ["ops.abandoned_incident"]
            assert notes[0]["detail"].startswith("abandoned by session ab12cd34: incident ")
            assert "incident-w14-0007" in notes[0]["detail"]
            head = gateway.core.ledger.head
            assert head is not None and ops.floor == head.seq, "the note is below the floor"

    anyio.run(main)


@pytest.mark.parametrize("limit", [1, 3])
def test_the_incident_listing_route_takes_a_limit(limit: int) -> None:
    async def main() -> None:
        async with SimHost.open(TOKEN) as sim:
            for n in range(5):
                await sim.world.raise_alert(
                    f"incident-r15-l{n}", (sim.root,), detector="monitor.invariant", detail="x"
                )
            transport = httpx2.ASGITransport(app=sim.app(), client=("10.30.0.2", 50000))
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://gateway-control:8081",
                headers={"Authorization": f"Bearer {TOKEN}"},
            ) as control:
                reply = await control.get("/control/v1/incidents", params={"limit": limit})
                assert reply.status_code == 200
                assert len(reply.json()["incidents"]) == limit

    anyio.run(main)
