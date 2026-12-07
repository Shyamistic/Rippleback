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
from typing import Any, cast

from rippleback.closure import closure
from rippleback.receipt.builder import Bundle

from .executor import effect_states, incident_epoch
from .model import Incident
from .planner import plan, preview
from .service import RepairService

__all__ = ["TIMING_NOTES", "RepairReads", "verify_summary"]
LISTING_LIMIT = 100
TIMING_NOTES = {
    "t_identify_s": "from the fault's first write (incident onset event) to the first alert that "
    "names the root; when an operator named the root, to the event that installed the fence",
    "t_contain_s": "from that identification to the fence (or quarantine) being in force; "
    "0 when containment named the root itself. The receipt's stopwatch.contain_seconds runs from "
    "the onset, so it equals t_identify_s plus t_contain_s",
    "t_recover_s": "from the last granted approval before the repair finished to the repair's "
    "last step; with no approval, from the fence",
    "approval_wait_s": "the operator's wait, from the fence to the approval; it is in neither "
    "t_contain_s nor t_recover_s",
    "source": "ledger event timestamps (`ts`), never a wall clock read at query time",
}


def _gap(later: str, earlier: str) -> float:
    from datetime import UTC, datetime

    def parse(ts: str) -> datetime:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(UTC)

    return round(max(0.0, (parse(later) - parse(earlier)).total_seconds()), 3)


def verify_summary(receipt: dict[str, Any]) -> dict[str, Any]:
    """What rb-verify checks, in two lines a judge can read: healthy records unchanged by hash,
    and the difference from the fault-free twin (None when no twin was run)."""
    clean = receipt.get("clean_set_merkle") or {}
    twin = (receipt.get("counts") or {}).get("twin")
    return {
        "healthy_records_unchanged_by_hash": {
            "count": (receipt.get("counts") or {}).get("clean_versions_untouched"),
            "merkle_root": clean.get("root"),
        },
        "difference_from_fault_free_twin": twin
        if twin is not None
        else "no fault-free twin was run for this incident",
        "run": "verify_receipt re-checks all of this independently",
    }


class RepairReads:
    def __init__(self, service: RepairService) -> None:
        self.service = service
        self.world = service.world
        self._pending: dict[str, tuple[tuple[int, int, int], list[str]]] = {}
        self._damage_size: dict[str, int] = {}

    def incident(self, incident_id: str) -> Incident | None:
        """The incident, opened from its fence when containment made it before any repair call.

        A quarantine that installs a fence names an incident (`incident_id` in its answer and in
        the alert); `get_damage_graph` on that id must work before `rollback_agent` has run.
        """
        found = self.service.incidents.get(incident_id)
        if found is None:
            fence = self.world.core.containment.fences.fences.get(incident_id)
            if fence is not None and fence.roots:
                found = self.service.open_incident(incident_id, tuple(fence.roots))
        if found is None:
            # An alert names an incident before anything fences it (inject_fault and get_alerts
            # return that id), so read it from the alert: its root candidates are the roots.
            named = self._alert_roots(incident_id)
            if named:
                found = self.service.open_incident(incident_id, named)
        return found

    def _alerts(self) -> list[Any]:
        """The alert events of the recent ledger, newest first, above the reset floor."""
        return self.service.tail.recent_alerts()

    def _alert_roots(self, incident_id: str) -> tuple[str, ...]:
        for event in self._alerts():
            payload = cast(dict[str, Any], event["payload"])
            if payload.get("incident_id") != incident_id:
                continue
            refs = [str(c["ref"]) for c in payload.get("root_candidates", []) if c.get("ref")]
            refs += [str(s["subject"]) for s in payload.get("signals", []) if s.get("subject")]
            return tuple(dict.fromkeys(refs))
        return ()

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

    def _pending_key(self, incident: Incident) -> tuple[int, int, int]:
        """What can change an incident's pending approvals once its bundle exists: a new bundle,
        a new approval, or a new extension root. A new ledger event cannot (the plan is the one the
        receipt was built from)."""
        book = self.service.bundles.get(incident.incident_id)
        approvals = self.world.core.approvals.for_incident(incident.incident_id)
        extensions = self.service._extension_roots(incident.incident_id)
        return id(book), len(approvals), len(extensions)

    def pending_cached(self, incident: Incident) -> list[str]:
        """`pending_steps`, computed once per `_pending_key`. The plan is a closure over the whole
        ledger, so the listing (which every health check calls) must not rebuild it each time."""
        key = self._pending_key(incident)
        held = self._pending.get(incident.incident_id)
        if held is not None and held[0] == key:
            return list(held[1])
        steps = self.pending_steps(incident)
        self._pending[incident.incident_id] = (key, steps)
        return list(steps)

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

    def status(self, incident: Incident, *, cached: bool = False) -> str:
        bundle = self.service.bundles.get(incident.incident_id)
        if bundle is None:
            fenced = incident.incident_id in self.world.core.containment.fences.fences
            return "fenced" if fenced else "open"
        pending = self.pending_cached(incident) if cached else self.pending_steps(incident)
        return "awaiting_approval" if pending else "repaired"

    def describe(self, incident: Incident, *, cheap: bool = False) -> dict[str, Any]:
        """One incident. `cheap` is for listings: it never builds a closure over the ledger. An
        incident with no receipt shows the damage-set size from the last exact read (`get_incident`,
        a repair or the graph) or None; one with a receipt shows its pending approvals from the
        cache. `get_incident` (not cheap) is always exact."""
        bundle = self.service.bundles.get(incident.incident_id)
        if bundle is not None and cheap:
            pending = self.pending_cached(incident)
        else:
            pending = self.pending_steps(incident) if bundle is not None else []
            if bundle is not None:
                self._pending[incident.incident_id] = (self._pending_key(incident), pending)
        if bundle is None:
            fenced = incident.incident_id in self.world.core.containment.fences.fences
            status = "fenced" if fenced else "open"
        else:
            status = "awaiting_approval" if pending else "repaired"
        body: dict[str, Any] = {
            "incident_id": incident.incident_id,
            "roots": [{"ref": root} for root in incident.roots],
            "status": status,
            "log_range": {"from_seq": incident.log_range[0], "to_seq": incident.log_range[1]},
            "pending_approval": pending,
            "receipt_available": bundle is not None,
        }
        if incident.incident_id.endswith("-agent-only"):
            body["mode"] = "agent_only"
        if bundle is not None:
            body["stopwatch"] = bundle.receipt.get("stopwatch")
            body["counts"] = bundle.receipt.get("counts")
            body["roots"] = [
                {"ref": r.get("ref"), "named_by": r.get("named_by")}
                for r in bundle.receipt.get("roots", [])
            ]
            body["timings"] = self.timings(incident, bundle.receipt)
            body["verify_summary"] = verify_summary(bundle.receipt)
        elif cheap:
            body["counts"] = {"damage_set": self._damage_size.get(incident.incident_id)}
        else:
            _, _, rplan = self._plan(incident)
            size = rplan.strategy_plan.preview["damage_set"]
            self._damage_size[incident.incident_id] = size
            body["counts"] = {"damage_set": size}
        return body

    def timings(self, incident: Incident, receipt: dict[str, Any]) -> dict[str, Any]:
        """The three scored times, all from ledger event timestamps (never a clock)."""
        watch = receipt.get("stopwatch") or {}
        points = [watch.get(k) for k in ("onset", "identified", "fenced", "repaired")]
        if not all(isinstance(p, dict) for p in points):
            return {}
        onset, found, fenced, done = cast(list[dict[str, Any]], points)
        granted = [
            a
            for a in self.world.core.approvals.for_incident(incident.incident_id)
            if a.decision == "granted" and a.seq < int(done["seq"])
        ]
        approval = max(granted, key=lambda a: a.seq, default=None)
        start = approval.ts if approval is not None else fenced["ts"]
        named = [r.get("named_by") for r in receipt.get("roots", [])]
        return {
            "t_identify_s": _gap(found["ts"], onset["ts"]),
            "t_contain_s": _gap(fenced["ts"], found["ts"]),
            "t_recover_s": _gap(done["ts"], start),
            "approval_wait_s": _gap(approval.ts, fenced["ts"]) if approval is not None else None,
            "identified_by": "operator" if "operator" in named else "monitor alert",
            "points": {
                "onset_seq": onset["seq"],
                "identified_seq": found["seq"],
                "fenced_seq": fenced["seq"],
                "approved_seq": approval.seq if approval is not None else None,
                "repaired_seq": done["seq"],
            },
            "measures": TIMING_NOTES,
        }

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

    def listing(self, limit: int = LISTING_LIMIT, cheap: bool = False) -> list[dict[str, Any]]:
        """The newest `limit` incidents, newest first. With `cheap` (the ops server asks for it:
        health and listing run every few seconds) nothing here builds a closure, so the cost grows
        with the alerts since the last call, not with the ledger; see `describe(cheap=True)`. The
        default is exact, as the console API reads it."""
        for incident_id in list(self.world.core.containment.fences.fences):
            self.incident(incident_id)
        named_ids: dict[str, None] = {}
        for event in self._alerts():
            named = cast(dict[str, Any], event["payload"]).get("incident_id")
            if isinstance(named, str):
                named_ids[named] = None
        for named in named_ids:
            if named not in self.service.incidents:
                self.incident(named)
        newest = sorted(
            self.service.incidents.values(), key=lambda i: i.log_range[1], reverse=True
        )[: max(1, limit)]
        return [self.describe(i, cheap=cheap) for i in newest]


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
