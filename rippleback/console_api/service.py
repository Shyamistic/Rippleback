"""The console API: `contracts/console_api.md` over a live backend.

Every time this service returns is read from the ledger: an event's `ts`, a receipt's stopwatch, or
the `approved_at` of the approval event the control API appended. It never reads its own clock for a
value it shows, and it never recomputes a closure, a count or a hash.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any, Final

from .backends import Backend
from .control import ConsoleError
from .verify import run_verifier, verifier_command

__all__ = ["ConsoleService"]

logger = logging.getLogger("rippleback.console_api")

COUNT_KEYS: Final = (
    "damage_set",
    "restored",
    "rederived",
    "effects_cancelled",
    "effects_compensated",
    "tasks_redone",
    "tasks_cancelled",
    "open_items",
    "clean_versions_untouched",
)
# the planner's step kinds to the receipt's count names
PLAN_COUNTS: Final = {
    "restore": "restored",
    "tombstone": "restored",
    "cancel_effect": "effects_cancelled",
    "compensate_effect": "effects_compensated",
    "redo_task": "tasks_redone",
    "cancel_task": "tasks_cancelled",
    "open_item": "open_items",
}
HOST_STATUS: Final = {
    "open": "open",
    "fenced": "contained",
    "awaiting_approval": "awaiting_approval",
    "repaired": "repaired",
}
FINAL_JOB: Final = frozenset({"done", "error", "awaiting_approval"})
POLL_S: Final = 0.1


class ConsoleService:
    def __init__(self, backend: Backend) -> None:
        self.backend = backend
        self.revision = 0  # bumped on every change of state the console shows
        self._approvals: dict[str, dict[str, Any]] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._executed: set[str] = set()
        self._verified: dict[str, dict[str, Any]] = {}
        self._agents: dict[str, str] = {}
        self._comparisons: dict[str, dict[str, Any]] = {}
        self._background: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        for task in list(self._background):
            task.cancel()
        await asyncio.gather(*self._background, return_exceptions=True)

    def _spawn(self, work: Any) -> None:  # noqa: ANN401
        task = asyncio.create_task(work)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def _changed(self) -> None:
        self.revision += 1

    # ----- reads -----------------------------------------------------------------------------
    async def health(self) -> dict[str, Any]:
        body = await self.backend.control.get("/health")
        return {
            "backend": self.backend.name,
            "note": self.backend.note,
            "gateway_id": body.get("gateway_id"),
            "status": body.get("status"),
            "ledger": body.get("ledger"),
            "comparison_available": self.backend.comparison_available,
            "revision": self.revision,
        }

    async def incidents(self) -> list[dict[str, Any]]:
        listing = await self.backend.control.get("/incidents")
        head_seq, head_hash = await self.backend.head()
        health = await self.backend.control.get("/health")
        alerts = await self.backend.alerts()
        for item in listing.get("incidents", []):
            iid = str(item["incident_id"])
            if iid not in self._agents and item.get("mode") is None:
                with contextlib.suppress(ConsoleError):
                    self._agents[iid] = await self._agent_of(item)
        return [
            self._summary(item, head_seq, head_hash, str(health.get("gateway_id", "")), alerts)
            for item in listing.get("incidents", [])
            if item.get("mode") is None
        ]

    async def _item(self, incident_id: str) -> dict[str, Any]:
        body = await self.backend.control.get(f"/incidents/{incident_id}")
        return dict(body)

    def _status(self, item: dict[str, Any]) -> str:
        iid = str(item["incident_id"])
        if iid in self._verified:
            return "verified"
        job = self._jobs.get(iid)
        if job is not None and job["status"] in ("queued", "running"):
            return "repairing"
        if iid in self._approvals and iid not in self._executed:
            return "approved"
        return HOST_STATUS.get(str(item.get("status")), str(item.get("status")))

    def _summary(
        self,
        item: dict[str, Any],
        head_seq: int,
        head_hash: str,
        gateway_id: str,
        alerts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        iid = str(item["incident_id"])
        status = self._status(item)
        log_range = item.get("log_range") or {"from_seq": 1, "to_seq": head_seq}
        alert = _alert_for(iid, int(log_range["from_seq"]), alerts)
        raw_counts = item.get("counts") or {}
        counts = {key: int(raw_counts.get(key, 0)) for key in COUNT_KEYS}
        finished = status in ("repaired", "verified")
        return {
            "incident_id": iid,
            "run_id": str(item.get("run_id", "")),
            "gateway_id": gateway_id,
            "mode": "sim" if self.backend.name == "simulation" else "docker",
            "status": status,
            "log_range": log_range,
            "chain": {"head_seq": head_seq, "head_hash": head_hash, "event_count": head_seq},
            "roots": [
                {
                    "ref": str(root["ref"]),
                    "named_by": "detector",
                    "named_at_seq": int(alert["seq"]) if alert else 0,
                    "evidence": [],
                }
                for root in item.get("roots", [])
            ],
            "stopwatch": item.get("stopwatch") if finished else None,
            "timings": item.get("timings") if finished else None,
            "verify_summary": item.get("verify_summary") if finished else None,
            "counts": counts,
            "counts_source": "receipt" if "restored" in raw_counts else "plan",
            "pending_approval": list(item.get("pending_approval") or []),
            "alert": alert,
            "approval": self._approvals.get(iid),
            "job": self._jobs.get(iid),
            "agent_id": self._agents.get(iid),
            "receipt_available": bool(item.get("receipt_available")),
            "backend": self.backend.name,
        }

    async def graph(self, incident_id: str) -> dict[str, Any]:
        body = await self.backend.control.get(f"/incidents/{incident_id}/graph")
        _, head_hash = await self.backend.head()
        nodes = [
            {
                "ref": node["ref"],
                "label": str(node["ref"]).split(":", 1)[-1],
                "kind": node.get("kind", "object"),
                "tainted": bool(node.get("tainted", True)),
                "rule": node["rule"],
                "via": node.get("via"),
            }
            for node in body.get("nodes", [])
        ]
        return {
            "incident_id": incident_id,
            "roots": body.get("roots", []),
            "nodes": nodes,
            "edges": body.get("edges", []),
            "head_seq": body.get("as_of_seq", 0),
            "head_hash": head_hash,
        }

    async def preview(self, incident_id: str) -> dict[str, Any]:
        item = await self._item(incident_id)
        plan = await self.backend.control.get(f"/incidents/{incident_id}/preview")
        head_seq, head_hash = await self.backend.head()
        counts = {key: 0 for key in COUNT_KEYS}
        for kind, number in plan.get("counts", {}).items():
            if kind in PLAN_COUNTS:
                counts[PLAN_COUNTS[kind]] += int(number)
        counts["damage_set"] = int(plan.get("counts", {}).get("damage_set", 0))
        pending = list(item.get("pending_approval") or [])
        status = self._status(item)
        return {
            "incident_id": incident_id,
            "status": "executed"
            if incident_id in self._executed
            else "approved"
            if incident_id in self._approvals and not pending
            else "ready",
            "requires_approval": bool(pending),
            "counts": counts,
            "counts_source": "plan",
            "steps": plan.get("steps", []),
            "damage_set_hash": plan.get("damage_set_hash"),
            "pending_approval": pending,
            "restored_versions": [],
            "effects": [],
            "tasks": [],
            "open_items": [],
            "phase": status,
            "ledger_head": {"seq": head_seq, "hash": head_hash},
        }

    async def receipt(self, incident_id: str) -> dict[str, Any]:
        code, body = await self.backend.control.status(f"/incidents/{incident_id}/receipt")
        if code == 404:
            raise ConsoleError(404, "NO_RECEIPT", f"incident {incident_id} has no receipt yet")
        if code != 200:
            raise ConsoleError(
                502, "CONTROL_API_ERROR", "the control API could not give the receipt"
            )
        return dict(body)

    async def baselines(self, incident_id: str) -> dict[str, Any]:
        await self._item(incident_id)
        known = self._comparisons.get(incident_id)
        if known is not None:
            return {"incident_id": incident_id, **known}
        if not self.backend.comparison_available:
            return {
                "incident_id": incident_id,
                "state": "unavailable",
                "baselines": [],
                "note": "The real stack cannot fork its ledger, so B1 and B2 are not run here.",
            }
        return {
            "incident_id": incident_id,
            "state": "waiting",
            "baselines": [],
            "note": "The comparison runs when the repair has finished.",
        }

    async def containment(self) -> dict[str, Any]:
        agents = (await self.backend.control.get("/agents")).get("agents", [])
        state = await self.backend.control.get("/containment")
        return {"backend": self.backend.name, "agents": agents, "containment": state}

    async def events(self, since_seq: int, limit: int = 100) -> list[dict[str, Any]]:
        return await self.backend.events(since_seq, limit)

    # ----- controls --------------------------------------------------------------------------
    async def quarantine(self, agent_id: str, reason: str) -> dict[str, Any]:
        body = await self.backend.control.post(
            f"/agents/{agent_id}/quarantine", {"reason": reason or "console"}
        )
        self._changed()
        return dict(body)

    async def release(self, agent_id: str) -> dict[str, Any]:
        body = await self.backend.control.post(f"/agents/{agent_id}/release")
        self._changed()
        return dict(body)

    async def contain(self, incident_id: str, agent_id: str | None) -> dict[str, Any]:
        """Fence the incident and plan its repair: the control API's rollback of the agent whose
        work the incident's roots name. The steps that need approval wait for `approve`."""
        item = await self._item(incident_id)
        agent = agent_id or await self._agent_of(item)
        self._agents[incident_id] = agent
        started = await self.backend.control.post(
            f"/agents/{agent}/rollback",
            {"mode": "sound", "idempotency_key": f"console-contain-{incident_id}"},
        )
        self._track(incident_id, "contain", str(started["job_id"]))
        return {"incident_id": incident_id, "agent_id": agent, **started}

    async def approve(self, incident_id: str, approved_by: str) -> dict[str, Any]:
        name = approved_by.strip()
        if not name:
            raise ConsoleError(400, "INVALID_APPROVAL", "approved_by is required")
        plan = await self.backend.control.get(f"/incidents/{incident_id}/preview")
        body = await self.backend.control.post(
            f"/incidents/{incident_id}/approve",
            {"approved_by": name, "damage_set_hash": plan.get("damage_set_hash")},
        )
        approval = {
            "incident_id": incident_id,
            "status": "approved",
            "approved_by": body.get("approved_by", name),
            "approved_at": body["approved_at"],  # the approval event's ledger time
            "approval_event": body["approval_event"],
            "ledger_head": body["ledger_head"],
        }
        self._approvals.setdefault(incident_id, approval)
        self._changed()
        return self._approvals[incident_id]

    async def execute(self, incident_id: str) -> dict[str, Any]:
        await self._item(incident_id)
        started = await self.backend.control.post(f"/incidents/{incident_id}/execute")
        self._track(incident_id, "execute", str(started["job_id"]))
        return {"incident_id": incident_id, **started}

    async def verify(self, incident_id: str) -> dict[str, Any]:
        item = await self._item(incident_id)
        if self._status(item) not in ("repaired", "verified"):
            raise ConsoleError(409, "NOT_REPAIRED", "the receipt is final only after the repair")
        command = verifier_command()
        if command is None:
            raise ConsoleError(501, "NO_VERIFIER", "rb-verify is not installed in this deployment")
        code, bundle = await self.backend.control.status(f"/incidents/{incident_id}/bundle")
        if code != 200:
            raise ConsoleError(404, "NO_RECEIPT", f"incident {incident_id} has no bundle")
        report = await run_verifier(bundle, command)
        checks = [
            {
                "id": check.get("id"),
                "name": check.get("name"),
                "result": check.get("result"),
                "detail": str(check.get("detail", ""))[:300],
            }
            for check in report.get("checks", [])
            if isinstance(check, dict)
        ]
        receipt = await self.receipt(incident_id)
        result = {
            "incident_id": incident_id,
            "verdict": "pass" if report.get("verdict") == "pass" else "fail",
            "checks": checks,
            "verifier": "rb-verify, the independent checker, run on this incident's export bundle",
            "ran_on": self.backend.note,
            "verified_at": receipt["stopwatch"]["verified"],  # the receipt's ledger point
        }
        if result["verdict"] == "pass":
            self._verified[incident_id] = result
        self._changed()
        return result

    def verification(self, incident_id: str) -> dict[str, Any] | None:
        return self._verified.get(incident_id)

    # ----- jobs and the comparison -----------------------------------------------------------
    def _track(self, incident_id: str, kind: str, job_id: str) -> None:
        self._jobs[incident_id] = {"kind": kind, "job_id": job_id, "status": "queued"}
        self._changed()
        self._spawn(self._follow(incident_id, kind, job_id))

    async def _follow(self, incident_id: str, kind: str, job_id: str) -> None:
        while True:
            try:
                job = await self.backend.control.get(f"/jobs/{job_id}")
            except ConsoleError as error:
                job = {"status": "error", "error": {"code": error.code, "message": error.message}}
            state = {
                "kind": kind,
                "job_id": job_id,
                "status": job["status"],
                "progress": job.get("progress", ""),
                "error": job.get("error"),
            }
            if state != self._jobs.get(incident_id):
                self._jobs[incident_id] = state
                self._changed()
            if job["status"] in FINAL_JOB:
                break
            await asyncio.sleep(POLL_S)
        if job["status"] == "done":
            self._executed.add(incident_id)
            self._changed()
            self._start_comparison(incident_id)

    def _start_comparison(self, incident_id: str) -> None:
        agent = self._agents.get(incident_id)
        if not self.backend.comparison_available or agent is None:
            return
        self._comparisons[incident_id] = {"state": "running", "baselines": [], "note": ""}
        self._changed()

        async def run() -> None:
            try:
                baselines = await self.backend.compare(agent)
                self._comparisons[incident_id] = {
                    "state": "done",
                    "baselines": baselines,
                    "note": "Each strategy was executed to the end; none is an estimate.",
                }
            except Exception as error:  # the comparison reports its failure to the console
                logger.exception("comparison failed")
                self._comparisons[incident_id] = {
                    "state": "error",
                    "baselines": [],
                    "note": f"The comparison failed: {type(error).__name__}: {error}",
                }
            self._changed()

        self._spawn(run())

    async def _agent_of(self, item: dict[str, Any]) -> str:
        for root in item.get("roots", []):
            ref = str(root.get("ref", ""))
            if ref.startswith("task:"):
                page = await self.backend.control.get("/events", task_id=ref[5:], limit=1)
                for event in page.get("items", []):
                    if event.get("agent_id"):
                        return str(event["agent_id"])
        raise ConsoleError(
            400, "AGENT_UNKNOWN", "the incident's roots do not name an agent; pass agent_id"
        )


def _alert_for(
    incident_id: str, from_seq: int, alerts: list[dict[str, Any]]
) -> dict[str, Any] | None:
    named = [a for a in alerts if a.get("incident_id") == incident_id]
    if named:
        return named[0]
    open_ = [a for a in alerts if a.get("incident_id") is None and int(a["seq"]) >= from_seq]
    return open_[0] if open_ else None
