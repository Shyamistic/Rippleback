"""The repair tools both repair-capable ops backends share.

`rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`,
`list_incidents` and `get_incident` call the control API's repair routes (`/agents/{id}/rollback`,
`/incidents/...`, `/jobs/{id}`; CONTROL_API.md). The simulation backend sends them
to the simulation host and the gateway backend to the real gateway; the routes and the shapes they
answer are the same, so this code is the same. A backend using it supplies `_call` (a request to
that control API that returns the status and the JSON body), `agent_hint` (what a wrong agent id is
told) and `ran_on` (what `verify_receipt` says the bundle came from).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

import anyio

from .backend import RollbackRequest
from .envelope import ErrorCode, JsonObject, OpsError, backend_restarting, invalid_input, not_found
from .jobs import AWAITING_APPROVAL, JobWork, ProgressFn
from .pagination import SeqPage, Window
from .verifier import run_verifier, verifier_command

logger = logging.getLogger("rippleback.ops.repair")

INCIDENT_HINT: Final = "Call list_incidents for the current incident ids."
APPROVAL_PENDING: Final = (
    "This incident still has items awaiting approval; call approve_repair first."
)
POLL_S: Final = 0.1
DETAIL_CHARS: Final = 300
FOLLOW_UP: Final = (
    "The plan is applied except the steps that need a human. Call approve_repair with this "
    "incident_id, then execute_repair, then get_receipt and verify_receipt."
)


def _objects(body: Mapping[str, Any], key: str) -> list[JsonObject]:
    values = body.get(key, [])
    return [v for v in values if isinstance(v, dict)] if isinstance(values, list) else []


class RepairTools:
    """Mixin: the repair tools over a control API."""

    agent_hint: str = "Call list_agents for the current agent ids."
    ran_on: str = ""
    where: str = "the simulation"
    releases_fence: bool = False
    """The real gateway does not release an incident's fence when its repair finishes (the
    contain service says the repair does, after its verify step), so the tool does."""
    where_adj: str = "simulated"
    refuser: str = "simulation"

    async def _call(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[int, JsonObject]:
        raise NotImplementedError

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
                    f"The {self.where_adj} repair stopped with an error ({kind}); "
                    "call reset_demo_data "
                    "to restore the scenario.",
                )
            if state in settled:
                return job
            line = job.get("progress")
            if isinstance(line, str) and line:
                progress(line)
            await anyio.sleep(POLL_S)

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
        for extra in ("timings", "verify_summary"):
            if incident.get(extra):
                body[extra] = incident[extra]
        if any(r.get("named_by") == "operator" for r in _objects(incident, "roots")):
            body["root_declared_by_operator"] = True
        if incident.get("pending_approval"):
            body["pending_approval"] = incident["pending_approval"]
        return body

    async def list_incidents(self, window: Window) -> SeqPage:
        _, body = await self._call("GET", "/incidents", params={"cheap": 1})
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

    # ----- rollback, approval, execution ---------------------------------------------------

    async def rollback_agent(self, request: RollbackRequest) -> JobWork:
        if request.root is not None:
            return self._declared_rollback(request)
        if not request.agent_id:
            raise invalid_input("Give agent_id (from list_agents) or root.")
        if request.agent_id not in await self._agent_ids():
            raise not_found("agent", request.agent_id, self.agent_hint)
        mode = "sound" if request.mode == "damage_set" else "agent_only"

        async def work(progress: ProgressFn) -> JsonObject:
            progress(f"Computing the damage set and repairing it in {self.where}.")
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

    def _declared_rollback(self, request: RollbackRequest) -> JobWork:
        """Repair from a root the judge named: the same plan, approval and receipt path."""
        if request.mode != "damage_set":
            raise invalid_input("A declared root is repaired with mode damage_set only.")
        root = str(request.root)

        async def work(progress: ProgressFn) -> JsonObject:
            progress(f"Fencing and repairing from the root you named, {root}, in {self.where}.")
            status, started = await self._call(
                "POST", "/incidents/declare-root", body={"root": root}
            )
            if status == 404:
                raise not_found("root", root, str(started.get("message", INCIDENT_HINT)))
            if status != 202:
                raise backend_restarting()
            job = await self._follow(
                str(started["job_id"]), progress, settled=frozenset({"done", AWAITING_APPROVAL})
            )
            result = self._result(job, request.mode)
            result["root_declared_by_operator"] = root
            if result["status"] == AWAITING_APPROVAL and request.auto_approve:
                incident_id = str(result["incident_id"])
                await self._approve(incident_id, None, "auto-approve")
                result = await self._execute(incident_id, progress)
                result["root_declared_by_operator"] = root
            elif result["status"] == AWAITING_APPROVAL:
                progress(FOLLOW_UP)
            return result

        return work

    def _result(self, job: Mapping[str, Any], mode: str) -> JsonObject:
        raw = job.get("result")
        result = dict(raw) if isinstance(raw, dict) else {}
        result["mode"] = mode
        if result.get("nothing_to_roll_back"):
            result["status"] = "nothing_to_roll_back"
            result["note"] = (
                f"{result.get('agent_id')} has done no work since the last reset, so there was "
                "nothing to roll back. No incident was opened and nothing was changed."
            )
            return result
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
                raise invalid_input(
                    f"The {self.refuser} refused that approval; check the step ids."
                )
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
        progress(f"Executing the approved repair in {self.where}.")
        status, started = await self._call("POST", f"/incidents/{incident_id}/execute", body={})
        if status != 202:
            raise backend_restarting()
        job = await self._follow(str(started["job_id"]), progress, settled=frozenset({"done"}))
        result = self._result(job, "damage_set")
        result.pop("mode", None)
        if self.releases_fence:
            await self._call("POST", f"/incidents/{incident_id}/fence/release", body={})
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
        summary = self._summary(await self._incident_body(incident_id))
        extra = {k: summary[k] for k in ("timings", "verify_summary") if k in summary}
        return {**receipt, "ops_summary": extra} if extra else receipt

    async def live_head(self) -> str | None:
        """The live ledger head as `SEQ:HASH`, or None when this backend has none."""
        return None

    async def verify_receipt(
        self,
        incident_id: str,
        max_lag_events: int | None = None,
        current_head: str | None = None,
        include_bundle: bool = False,
    ) -> JsonObject:
        verifier = verifier_command()
        if verifier is None:
            raise OpsError(
                ErrorCode.UNSUPPORTED,
                "The independent verifier (rb-verify) is not installed in this deployment.",
            )
        extra: list[str] = []
        if max_lag_events is not None or current_head is not None:
            head = current_head or await self.live_head()
            if head is None:
                raise invalid_input(
                    f"The {self.where} has no live ledger head to compare with. Pass "
                    "current_head as SEQ:HASH, read from the witness or the ledger."
                )
            extra = ["--current-head", head, "--max-lag", str(max_lag_events or 0)]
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
        report = await run_verifier(bundle, verifier, extra)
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
        freshness = report.get("freshness")
        asked = (
            {"freshness": freshness}
            if isinstance(freshness, dict) and freshness.get("requested")
            else {}
        )
        return {
            "incident_id": incident_id,
            "verdict": verdict,
            "checks": checks,
            **asked,
            **({"bundle": bundle} if include_bundle else {}),
            "verifier": "rb-verify, the independent checker, run on this incident's export bundle",
            "ran_on": self.ran_on,
        }

    async def _incident_graph(self, incident_id: str) -> JsonObject:
        await self._incident_body(incident_id)
        status, graph = await self._call("GET", f"/incidents/{incident_id}/graph")
        if status != 200:
            raise backend_restarting()
        return graph
