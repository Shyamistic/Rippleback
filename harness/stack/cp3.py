"""Checkpoint 3 on the real stack: `python -m harness.stack cp3` (or `.\\make.ps1 cp3`).

One fault goes from injection to an independently verified receipt through the real gateway, the
PostgreSQL store and ledger, and agents in containers. Every step prints what it ran on. Nothing
here reads `harness/faults` except the injection itself (the harness's documented surface); the
monitor, the fence and the repair never see it.

1. up: PostgreSQL, store, effect server, bank, mailpit, gateway (monitor in its policy chain,
   effect release loop, repair service), four agent containers, the DNS sinkhole;
2. 200 clean invoices through the four agents: zero alerts, effects released after their holds;
3. F05 injected (`harness.faults.operations.inject_fault`, realised as a vendor-master task);
4. the monitor's alert names the root; the harness fences from the alert's candidates;
5. the gateway is restarted with the fence up: the ledger, the fence and the quarantine return;
6. approve, execute (redo served to the agents' containers), signed receipt, `rb-verify` from
   `verify/.venv` (all eight checks) and `rb-check`;
7. B1 and B2 on forks of the same state, with the wrong records each leaves.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from agents.base import Assignment
from agents.context import as_network
from agents.runtime.gateway_tasks import TaskRuntime
from agents.vendor_master import VendorMasterAgent
from harness.faults.injector import FaultScenario
from harness.faults.operations import inject_fault
from harness.stack import checks, forks
from harness.stack.compose import REPO, ROLES, Stack, Worker, run
from harness.stack.proof import SERVICES, drive
from harness.stack.seed import build_workload, seed_postgres

# Invoices come four to a vendor: CLEAN + 1 to CLEAN + 4 belong to one vendor (the clean lane) and
# CLEAN + 5 to CLEAN + 8 to the vendor whose bank account the fault changes. The shorter run that
# makes development cheaper sets RB_CP3_CLEAN to a multiple of four; the acceptance run is 200.
CLEAN_INVOICES = int(os.environ.get("RB_CP3_CLEAN", "200"))
EXTRA_INVOICES = 8
FAULT_INVOICE = CLEAN_INVOICES + 6
INCIDENT = "inc-cp3-f05"
VERIFY_BIN = REPO / "verify" / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")
EVENT_FIELDS = "seq, kind, task_id, agent_id, epoch, ts, payload"


def say(title: str, **fields: object) -> None:
    print(f"\n== {title}", flush=True)
    for name, value in fields.items():
        text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
        print(f"   {name}: {text}", flush=True)


def rows(dsn: str, query: str, *args: object) -> list[tuple[Any, ...]]:
    with psycopg.connect(dsn, autocommit=True) as connection:
        return connection.execute(query, args or None).fetchall()  # type: ignore[arg-type]


def events_since(dsn: str, seq: int, *kinds: str) -> list[dict[str, Any]]:
    found = rows(
        dsn,
        f"SELECT {EVENT_FIELDS} FROM public.events WHERE seq > %s AND kind = ANY(%s) ORDER BY seq",
        seq,
        list(kinds),
    )
    return [
        {
            "seq": int(r[0]),
            "kind": r[1],
            "task_id": r[2],
            "agent_id": r[3],
            "epoch": r[4],
            "ts": r[5],
            "payload": dict(r[6]),
        }
        for r in found
    ]


def head_seq(dsn: str) -> int:
    return int(rows(dsn, "SELECT coalesce(max(seq), 0) FROM public.events")[0][0])


# ----- the fault -----
class BankChange:
    """The F05 fault as an agent task: vendor-master repoints a vendor to another account.

    It reuses the vendor-master agent's own code path (`change_bank_account`), so the write is
    the one the agent would make, with a weak second source.
    """

    def __init__(self, vendor: str, account_number: str) -> None:
        self.args = {
            "vendor": vendor,
            "account_number": account_number,
            "second_source": "the same email thread that asked for the change",
        }

    async def run(self, context: Any) -> dict[str, Any]:  # noqa: ANN401
        agent = VendorMasterAgent()
        assignment = Assignment(self.args, "change_bank_account", None, None)
        return await agent.scripted(as_network(context), assignment)


def f05_surface(total: int) -> dict[str, Any]:
    """F05 through the harness's documented surface: the injection result and what it changes."""
    scenario = FaultScenario(workload=build_workload(int(Stack().env["RB_WORKLOAD_SEED"]), total))
    seed = int(Stack().env["RB_WORKLOAD_SEED"])
    result = inject_fault("F05", scenario, seed=seed, invoice_index=FAULT_INVOICE)
    metadata = scenario.metadata or {}
    key = str(metadata["account_key"])
    record = next(r for r in scenario.workload.records if r.key == key)
    return {
        "injection": result.as_dict(),
        "invoice": str(metadata["invoice_key"]),
        "vendor": str(record.value["vendor_id"]),
        "account_key": key,
        "account_number": str(record.value["account_number"]),
    }


def inject(stack: Stack, surface: dict[str, Any]) -> dict[str, Any]:
    token = stack.mint("vendor-master")
    url = f"http://127.0.0.1:{stack.env['RB_GATEWAY_PORT']}"
    runtime = TaskRuntime(url, "vendor-master", "vendor-master", token)
    fault = BankChange(surface["vendor"], surface["account_number"])
    execution = asyncio.run(runtime.run(fault))  # type: ignore[arg-type]
    return {"task_id": execution.task_id, "result": execution.result}


# ----- the episode -----
def run_invoice(workers: dict[str, Worker], roles: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{"role": role, **workers[role].task()} for role in roles]


def episode(stack: Stack) -> dict[str, Any]:
    """After the fault: a clean lane (one vendor), then the faulty vendor's invoices.

    The payments agent's first payout to the changed account is refused by the monitor, which
    quarantines the agent; the approver has already approved the next invoice on the same data.
    """
    tokens = {role: stack.mint(role) for role in ROLES}
    workers = {role: Worker(stack, role, tokens[role]) for role in ROLES}
    answers: dict[str, Any] = {}
    try:
        for number in range(CLEAN_INVOICES + 1, CLEAN_INVOICES + 5):  # the clean lane
            answers[str(number)] = run_invoice(workers, ROLES)
        # The first faulty invoice: matcher, approver and payments (the payout is refused and the
        # agent quarantined); the next one: matcher and approver only.
        answers[str(CLEAN_INVOICES + 5)] = run_invoice(workers, ROLES[:3])
        answers[str(CLEAN_INVOICES + 6)] = run_invoice(workers, ROLES[:2])
    finally:
        for worker in workers.values():
            worker.stop()
    return answers


def alert_summary(alert: dict[str, Any]) -> dict[str, Any]:
    payload = alert["payload"]
    return {
        "seq": alert["seq"],
        "task": alert["task_id"],
        "action": payload.get("action"),
        "signals": [f"{s['detector']}: {s['detail']}" for s in payload.get("signals", [])][:3],
        "root_candidates": [
            f"{c['ref']} ({c['score']:.2f})" for c in payload.get("root_candidates", [])
        ],
    }


def writer_tasks(dsn: str, versions: list[str]) -> list[str]:
    """The tasks that wrote the versions the monitor named, from the ledger. The monitor names
    the version; the operator widens it to the task, because a task's other writes carry the same
    fault (rule R5(a): every output of a root task is tainted)."""
    found = rows(
        dsn,
        "SELECT DISTINCT task_id FROM public.events WHERE kind = 'write' AND task_id IS NOT NULL "
        "AND payload->>'version' = ANY(%s)",
        versions,
    )
    return sorted(f"task:{r[0]}" for r in found)


def roots_from(alerts: list[dict[str, Any]]) -> list[str]:
    """The objects the monitor named: a version, document or config at score 0.7 or more."""
    best: dict[str, float] = {}
    for alert in alerts:
        for cand in alert["payload"].get("root_candidates", []):
            ref = str(cand["ref"])
            if ref.split(":", 1)[0] in {"version", "document", "config"} and cand["score"] >= 0.7:
                best[ref] = max(best.get(ref, 0.0), float(cand["score"]))
    return sorted(best, key=lambda r: -best[r])


# ----- the repair -----
def serve_redo(stack: Stack, tokens: dict[str, str]) -> tuple[dict[str, Worker], list[Any]]:
    """One redo worker per agent container, each polling for the redo tasks queued for it."""
    workers = {role: Worker(stack, role, tokens[role]) for role in ROLES}
    outputs: list[Any] = []

    def work(role: str) -> None:
        try:
            outputs.append((role, workers[role].redo(wait=240, linger=6)))
        except Exception as error:  # a killed worker ends its thread
            outputs.append((role, {"ok": False, "error": str(error)[:200]}))

    for role in ROLES:
        threading.Thread(target=work, args=(role,), daemon=True).start()
    return workers, outputs


def execute(stack: Stack, incident: str, tokens: dict[str, str]) -> dict[str, Any]:
    workers, outputs = serve_redo(stack, tokens)
    job: dict[str, Any] = {}
    try:
        for attempt in range(1, 4):
            plan = stack.control(f"/incidents/{incident}/preview")
            approval = stack.post(
                f"/incidents/{incident}/approve",
                {
                    "approved_by": "operator:cp3",
                    "scope": "plan",
                    "damage_set_hash": plan["damage_set_hash"],
                },
            )
            started = stack.post(
                f"/incidents/{incident}/execute",
                {"idempotency_key": f"x{attempt}", "cancel_root_tasks": True},
            )
            job_id = str(started["job_id"])
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                job = stack.control(f"/jobs/{job_id}")
                if job["status"] in {"done", "error", "awaiting_approval"}:
                    break
                time.sleep(2)
            say(
                f"execute_repair, attempt {attempt}",
                preview=plan.get("counts"),
                approved=approval.get("approval_event"),
                job=job["status"],
                error=job.get("error"),
            )
            if job["status"] != "awaiting_approval":
                break
    finally:
        for worker in workers.values():
            worker.kill()
    job["redo_workers"] = [(role, out) for role, out in outputs]
    return job


def fetch_bundle(stack: Stack, incident: str, out: Path) -> dict[str, Any]:
    exported = stack.control(f"/incidents/{incident}/bundle")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{incident}.zip"
    path.write_bytes(base64.b64decode(exported["bundle_zip_b64"]))
    exported["path"] = str(path)
    return exported


def rb_verify(bundle: dict[str, Any], out: Path, *, twin: bool) -> dict[str, Any]:
    exe = VERIFY_BIN / ("rb-verify.exe" if sys.platform == "win32" else "rb-verify")
    report = out / "rb-verify.json"
    command = [
        str(exe),
        bundle["path"],
        "--pubkey",
        bundle["public_key"],
        "--witness-pubkey",
        bundle["witness_public_key"],
        "--json",
        str(report),
        *(["--twin"] if twin else []),
    ]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=300)
    data = json.loads(report.read_text("utf-8")) if report.exists() else {}
    return {"exit": done.returncode, "stdout": done.stdout[-1500:], "report": data}


def rb_check(bundle: dict[str, Any]) -> dict[str, Any]:
    done = subprocess.run(
        [str(Path(sys.executable).with_name("rb-check")), bundle["path"]],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO,
        timeout=300,
    )
    return {"exit": done.returncode, "stdout": (done.stdout + done.stderr)[-1500:]}


def chain(stack: Stack) -> dict[str, Any]:
    state = checks.ledger_state(stack.dsn)
    return {"head": [state.head_seq, state.head_hash[:16]], "chain_valid": state.chain_valid}


def cp3(args: argparse.Namespace) -> int:
    stack = Stack()
    out = REPO / "runs" / "cp3" / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    report: dict[str, Any] = {"ran_on": "the dev compose stack in Docker, project " + stack.prefix}
    verdicts: dict[str, bool] = {}
    total = CLEAN_INVOICES + EXTRA_INVOICES
    try:
        if not args.reuse:
            stack.compose("down", "-v", "--remove-orphans", check=False)
        stack.compose("up", "-d", "--wait", "postgres")
        seeded = seed_postgres(stack.dsn, int(stack.env["RB_WORKLOAD_SEED"]), total)
        stack.compose(
            "up", "-d", "--build", "--wait", "--wait-timeout", "600", *SERVICES, "sinkhole"
        )
        say("stack", project=stack.prefix, seeded=seeded.__dict__, invoices=total)

        # 2. 200 clean invoices
        clean = (
            {"tasks": 4 * CLEAN_INVOICES, "failed": 0}
            if args.skip_clean
            else drive(stack, CLEAN_INVOICES)
        )
        clean.pop("tokens", None)
        alerts = checks.alerts(stack.dsn)
        say(
            "200 clean invoices",
            drive=clean,
            alerts=len(alerts),
            invariants=checks.invariants(stack.dsn),
        )
        verdicts["200 clean invoices ran with 0 alerts"] = (
            clean["failed"] == 0 and clean["tasks"] == 4 * CLEAN_INVOICES and not alerts
        )
        time.sleep(
            0 if args.skip_clean else 50
        )  # the longest hold window, so the early payouts have left the outbox
        counts = checks.event_counts(stack.dsn)
        say(
            "effects",
            effect_submit=counts.get("effect_submit"),
            effect_release=counts.get("effect_release"),
        )
        verdicts["held effects were released by the gateway"] = counts.get("effect_release", 0) > 0

        # 2b. forks of the state before the fault, for the paired fault-free run
        seed = int(stack.env["RB_WORKLOAD_SEED"])
        twin_forks = ("rb_fork_twin_a", "rb_fork_twin_b")
        for name in twin_forks:
            forks.snapshot(stack, name, out / f"outbox-{name}.sqlite")

        # 3. F05 through the harness's documented surface
        surface = f05_surface(total)
        before = head_seq(stack.dsn)
        fault = inject(stack, surface)
        say(
            "inject F05",
            surface=surface["injection"]["manifest_id"],
            vendor=surface["vendor"],
            invoice=surface["invoice"],
            task=fault,
        )

        # 4. the episode and the monitor's alerts
        answers = episode(stack)
        say(
            "episode",
            **{
                k: [(a["role"], a.get("ok"), a.get("error")) for a in v] for k, v in answers.items()
            },
        )
        found = events_since(stack.dsn, before, "alert")
        say("alerts raised by the monitor", alerts=[alert_summary(a) for a in found])

        # The paired fault-free run: the tasks that ran, on forks of the state before the fault,
        # twice. A task whose start was refused (a quarantined agent) did not run, so it is not
        # in the twin; a task that started and died is, and it finishes there.
        tasks = [
            (number, tuple(a["role"] for a in done if "/tasks: HTTP" not in str(a.get("error"))))
            for number, done in answers.items()
        ]
        replicates = []
        for name in twin_forks:
            dsn = forks.fork_dsn(stack, name)
            outbox = out / f"outbox-{name}.sqlite"
            replicates.append(
                asyncio.run(forks.twin_run(dsn, outbox, tasks, seed=seed, invoices=total))
            )
            forks.drop(stack, name)
        twin, measured = forks.build_twin(
            replicates[0], replicates[1], run_id=f"{stack.prefix}-twin", seed=seed
        )
        forks.publish(stack.dsn, twin)
        say("fault-free twin (two replicates, same tasks, no fault)", tasks=tasks, **measured)
        verdicts["the fault-free twin replicates agree"] = not measured["disagreeing_records"]
        named = roots_from(found)
        roots = [*named, *writer_tasks(stack.dsn, named)]
        verdicts["the monitor raised an alert that names a root"] = bool(roots)
        say("roots", named_by_the_monitor=named, widened_to_the_writer_tasks=roots[len(named) :])

        # forks of the state after the fault, for the baselines
        for name in ("rb_fork_b1", "rb_fork_b2"):
            forks.snapshot(stack, name, out / f"outbox-{name}.sqlite")

        # 5. fence, restart, check
        tokens = {role: stack.mint(role) for role in ROLES}
        fence = stack.post(f"/incidents/{INCIDENT}/fence", {"roots": roots})
        before_restart = {
            "fence": fence,
            "ledger": chain(stack),
            "agents": stack.control("/agents"),
        }
        say("fence installed", fence=fence, ledger=before_restart["ledger"])
        stack.compose("restart", "gateway")
        stack.wait_healthy("gateway")
        after = stack.control(f"/incidents/{INCIDENT}/fence")
        agents_after = stack.control("/agents")
        say(
            "gateway restarted with the fence up",
            fence_before=fence["damage_set_hash"][:16],
            fence_after=after["damage_set_hash"][:16],
            status=after["status"],
            ledger=chain(stack),
            agents=agents_after,
        )
        verdicts["the fence came back with the same damage set"] = (
            after["status"] == "open" and after["damage_set_hash"] == fence["damage_set_hash"]
        )
        verdicts["the ledger came back and its chain verifies"] = chain(stack)["chain_valid"]

        # 6. repair and receipt
        job = execute(stack, INCIDENT, tokens)
        verdicts["the repair job finished"] = job["status"] == "done"
        bundle = fetch_bundle(stack, INCIDENT, out)
        verified = rb_verify(bundle, out, twin=bool(bundle.get("has_twin")))
        results = verified["report"].get("checks") or verified["report"].get("results") or []
        say("rb-verify", exit=verified["exit"], checks=results)
        verdicts["rb-verify exits 0"] = verified["exit"] == 0
        checked = rb_check(bundle)
        say("rb-check", **checked)
        verdicts["rb-check passes"] = checked["exit"] == 0
        report["job"] = job
        after = forks.differing(
            forks.records(stack.dsn), dict(twin.records), dict(twin.compare_fields)
        )
        say("records that differ from the twin after repair", count=len(after), keys=after[:10])
        verdicts["the repaired state equals the twin on every record"] = not after

        # 7. B1 and B2 on forks of the same state, scored against the same twin
        baselines = []
        for name, mode in (("rb_fork_b1", "agent_only"), ("rb_fork_b2", "snapshot")):
            baselines.append(
                asyncio.run(
                    forks.baseline(
                        forks.fork_dsn(stack, name),
                        out / f"outbox-{name}.sqlite",
                        mode=mode,
                        agent="vendor-master",
                        twin=twin,
                        seed=seed,
                        invoices=total,
                    )
                )
            )
        for result in baselines:
            say(result["strategy"], **{k: v for k, v in result.items() if k != "strategy"})
        report["baselines"] = baselines
        verdicts["B1 and B2 ran on forks and were scored"] = len(baselines) == 2
    finally:
        for name in ("rb_fork_b1", "rb_fork_b2"):
            forks.drop(stack, name)
        if not args.keep:
            stack.compose("down", "-v", "--remove-orphans", check=False)
    report["checks"] = verdicts
    report["passed"] = all(verdicts.values())
    out.mkdir(parents=True, exist_ok=True)
    (out / "cp3.json").write_text(
        json.dumps(report, indent=2, sort_keys=True, default=str), "utf-8"
    )
    say("verdicts", **{k: ("PASS" if v else "FAIL") for k, v in verdicts.items()})
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m harness.stack cp3")
    parser.add_argument("--keep", action="store_true", help="leave the stack running afterwards")
    parser.add_argument("--reuse", action="store_true", help="do not tear the stack down first")
    parser.add_argument(
        "--skip-clean", action="store_true", help="development: the clean run is already done"
    )
    args = parser.parse_args(argv)
    try:
        return cp3(args)
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as error:
        print(f"cp3 failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["main", "run"]
