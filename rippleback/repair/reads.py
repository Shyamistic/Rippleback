"""The incident reads of the control API: list, show, graph, receipt and export bundle.

`RepairReads` wraps one `RepairService` and answers the five read routes of
`rippleback/gateway/CONTROL_API.md` section 3.2. `rippleback.repair.host` (the simulation) and any
process that attaches a service to a real gateway set `ControlAPI.incident_reads` to one of these,
so the same routes serve both and the ops server cannot tell them apart. The reads need the service
to expose its `world` (view, ledger, core), as `RepairService` does.
"""

from __future__ import annotations

import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from rippleback.closure import closure
from rippleback.receipt.builder import Bundle

from .executor import effect_states, incident_epoch
from .model import Incident
from .planner import plan, preview
from .service import RepairService

__all__ = ["RepairReads"]


class RepairReads:
    def __init__(self, service: RepairService) -> None:
        self.service = service
        self.world = service.world

    def incident(self, incident_id: str) -> Incident | None:
        """The incident, opened from its fence when containment made it before any repair call.

        A quarantine that installs a fence names an incident (`incident_id` in its answer and in
        the alert); `get_damage_graph` on that id must work before `rollback_agent` has run.
        """
        found = self.service.incidents.get(incident_id)
        if found is None:
            fence = self.world.core.containment.fences.fences.get(incident_id)
            if fence is not None:
                found = self.service.open_incident(incident_id, tuple(fence.roots))
        return found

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

    def receipt(self, incident: Incident) -> dict[str, Any] | None:
        bundle = self.service.bundles.get(incident.incident_id)
        return None if bundle is None else dict(bundle.receipt)

    def bundle(self, incident: Incident) -> dict[str, Any] | None:
        """The bundle ZIP, base64, with the keys a verifier pins and whether it holds a twin."""
        bundle = self.service.bundles.get(incident.incident_id)
        return None if bundle is None else _export(bundle)

    def listing(self) -> list[dict[str, Any]]:
        for incident_id in list(self.world.core.containment.fences.fences):
            self.incident(incident_id)
        items = [self.describe(i) for i in self.service.incidents.values()]
        items.sort(key=lambda item: item["log_range"]["to_seq"], reverse=True)
        return items


def _export(bundle: Bundle) -> dict[str, Any]:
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
