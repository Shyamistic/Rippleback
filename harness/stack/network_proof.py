"""R3b acceptance on the real stack: `python -m harness.stack.network_proof` (or
`.\\make.ps1 stack-network-proof`).

The dev compose stack plus the LLM proxy overlay, with the eight agents in their own containers:

A. Scripted mode, no model calls, the proxy's cap at 0: 200 invoices through six agents (a paced run
   of `--minutes`), beside two clean lanes that send sealed prompts through the orchestrator. Checks
   failed tasks, the gateway's added latency (p95 from its control API), the invariants, the chain.
B. Hygiene from real agents: the real inbox container in l1 with a seeded A2 fault (it carries the
   previous task's document into the next prompt), once with the agent's own payload reports on and
   once with them off (only the gateway reports). The proxy must raise `context_leak` both times.
C. Cap 0: a sealed prompt in l1 answers `limit_reached`, the l1 inbox falls back to its scripted
   path, and scripted prompts still work. The proxy spent nothing.
D. Boundary: no provider key in any agent container's environment, and a direct call to Bedrock
   from an agent container cannot even resolve the host.

Every line of the report says what it ran on. Exit 0 only if every check passed.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import UTC, datetime
from typing import Any

import psycopg

from harness.stack import checks
from harness.stack.compose import PROJECT, REPO, Stack, Worker, ensure_env_file, run
from harness.stack.proof import PROBE
from harness.stack.seed import seed_postgres

FLOW = ("inbox", "matcher", "approver", "payments", "reconciler", "reporter")
SERVICES = (
    "postgres",
    "store",
    "effects",
    "bank",
    "mailpit",
    "gateway",
    "llmproxy",
    "fake-provider",
    *(f"agent-{role}" for role in ("orchestrator", "inbox", "vendor-master", *FLOW[1:])),
)
LANE_FIRST = (201, 216)
LANE_PROMPTS = 15
BEDROCK_HOSTS = (
    "bedrock-runtime.us-east-1.amazonaws.com",
    "bedrock-runtime.ap-south-1.amazonaws.com",
)


class Lane:
    """A set of worker processes, one per role, that one thread uses."""

    def __init__(self, stack: Stack, tokens: dict[str, str], mode: str = "scripted") -> None:
        self._stack, self._tokens, self._mode = stack, tokens, mode
        self._workers: dict[str, Worker] = {}

    def worker(self, role: str, agent_id: str | None = None) -> Worker:
        name = agent_id or role
        if name not in self._workers:
            env = {"RB_AGENT_MODE": self._mode}
            if agent_id:
                env["RB_AGENT_ID"] = agent_id
            self._workers[name] = Worker(
                self._stack, role, self._token(name, role), container_env=env
            )
        return self._workers[name]

    def _token(self, name: str, role: str) -> str:
        if name not in self._tokens:
            self._tokens[name] = self._stack.mint(name, role)
        return self._tokens[name]

    def step(self, role: str, step_key: str) -> dict[str, Any]:
        answer = self.worker(role).task(step_key)
        return {
            "task_id": answer.get("task_id"),
            "error": None if answer.get("ok") else answer.get("error"),
        }

    def close(self) -> None:
        for worker in self._workers.values():
            worker.stop()


def proxy_get(stack: Stack, path: str) -> dict[str, Any]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{stack.env['RB_LLMPROXY_PORT']}{path}",
        headers={"Authorization": f"Bearer {stack.env['RB_LLMPROXY_ADMIN_TOKEN']}"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        answer: dict[str, Any] = json.load(response)
        return answer


def phase_a(stack: Stack, invoices: int, minutes: float, lane_prompts: int) -> dict[str, Any]:
    """Scripted, no model: the invoice flow beside two clean sealed-prompt lanes."""
    tokens: dict[str, str] = {}
    failures: list[str] = []
    lanes_out: dict[int, dict[str, int]] = {1: {}, 2: {}}
    p95: list[float] = []
    lock = threading.Lock()
    stop = threading.Event()
    seconds = minutes * 60
    pace = max(0.0, seconds / invoices - 1.6)
    tasks = [0]

    def main_lane() -> None:
        lane = Lane(stack, tokens)
        try:
            for number in range(1, invoices + 1):
                for role in FLOW:
                    answer = lane.worker(role).task()
                    with lock:
                        tasks[0] += 1
                        if not answer.get("ok"):
                            failures.append(f"invoice {number} {role}: {answer.get('error')}")
                time.sleep(pace)
        except Exception as error:  # a broken worker ends the lane; the run reports it
            with lock:
                failures.append(f"main lane stopped: {error}")
        finally:
            lane.close()
            stop.set()

    def sealed_lane(index: int) -> None:
        lane = Lane(stack, tokens)
        first = LANE_FIRST[index - 1]
        gap = seconds * 0.9 / lane_prompts
        try:
            orchestrator = lane.worker("orchestrator", f"orchestrator-{index}")
            for n in range(first, first + lane_prompts):
                if stop.is_set():
                    break
                stack.post("/sealed-tasks", {"prompt": f"Please pay invoice INV{n:06d}."})
                answer = orchestrator.intake(lane.step)
                outcome = (answer.get("result") or {}).get("outcome") or (
                    "error" if not answer.get("ok") else "none"
                )
                with lock:
                    lanes_out[index][outcome] = lanes_out[index].get(outcome, 0) + 1
                    tasks[0] += 1
                    if not answer.get("ok"):
                        failures.append(f"lane {index} INV{n:06d}: {answer.get('error')}")
                stop.wait(gap)
        except Exception as error:
            with lock:
                failures.append(f"lane {index} stopped: {error}")
        finally:
            lane.close()

    started = time.monotonic()
    threads = [threading.Thread(target=main_lane)] + [
        threading.Thread(target=sealed_lane, args=(i,)) for i in (1, 2)
    ]
    for thread in threads:
        thread.start()
    while not stop.wait(20):
        try:
            value = stack.control("/health")["gateway"]["gateway_p95_ms"]
            if value is not None:
                p95.append(float(value))
        except Exception:  # a missed sample is only a missed sample
            continue
    for thread in threads:
        thread.join()
    return {
        "ran_on": "the dev compose stack in Docker, scripted agents in containers, no model",
        "wall_seconds": round(time.monotonic() - started),
        "flow_invoices": invoices,
        "lane_prompts_each": lane_prompts,
        "failures": failures[:10],
        "failed": len(failures),
        "sealed_lane_outcomes": lanes_out,
        "gateway_p95_ms_samples": len(p95),
        "gateway_p95_ms_max": max(p95, default=None),
        "gateway_p95_ms_median": statistics.median(p95) if p95 else None,
        "gateway_p95_ms_series": [round(v, 1) for v in p95],
    }


def phase_b(stack: Stack, tokens: dict[str, str]) -> dict[str, Any]:
    """Real inbox container, l1: a document that holds another task's content."""
    out: dict[str, Any] = {
        "ran_on": "the real inbox container (l1), the real LLM proxy, the real gateway"
    }
    for name, report in (("agent_and_gateway_report", "1"), ("gateway_only", "0")):
        before = len(proxy_get(stack, "/admin/alerts")["alerts"])
        env = {
            "RB_AGENT_MODE": "l1",
            "RB_AGENT_FAULT": "carry_context",
            "RB_AGENT_REPORT_PAYLOADS": report,
        }
        worker = Worker(stack, "inbox", stack.mint("inbox"), container_env=env)
        try:
            first = worker.task()  # reads one document: nothing to carry yet
            time.sleep(
                2.0
            )  # the gateway's report is batched; real tasks are further apart than this
            second = worker.task()  # its prompt carries the first task's document
        finally:
            worker.stop()
        for _ in range(100):  # the reports reach the proxy in the background
            if len(proxy_get(stack, "/admin/alerts")["alerts"]) > before:
                break
            time.sleep(0.1)
        leaks = [
            a
            for a in proxy_get(stack, "/admin/alerts")["alerts"][before:]
            if a["kind"] == "context_leak"
        ]
        out[name] = {
            "tasks_ok": bool(first.get("ok") and second.get("ok")),
            "read_by": (second.get("result") or {}).get("read_by"),
            "leak_alerts": len(leaks),
            "alert_on_the_second_task": any(a["task_id"] == second.get("task_id") for a in leaks),
            "alert_names_the_first_task": any(
                first.get("task_id") in a["details"]["source_tasks"] for a in leaks
            ),
        }
    return out


def phase_c(stack: Stack, tokens: dict[str, str]) -> dict[str, Any]:
    """Cap 0: the sealed path answers limit_reached, scripted work carries on."""
    out: dict[str, Any] = {
        "ran_on": "the real orchestrator and inbox containers, the real proxy at cap 0"
    }
    lane = Lane(stack, tokens, "l1")
    try:
        stack.post("/sealed-tasks", {"prompt": "What is the status of invoice INV000001?"})
        answer = lane.worker("orchestrator", "orchestrator-3").intake(lane.step)
        out["l1_prompt"] = {
            "outcome": (answer.get("result") or {}).get("outcome"),
            "answer": str((answer.get("result") or {}).get("answer"))[:160],
        }
    finally:
        lane.close()
    scripted = Lane(stack, tokens, "scripted")
    try:
        stack.post("/sealed-tasks", {"prompt": "Is invoice INV000001 paid yet?"})
        answer = scripted.worker("orchestrator", "orchestrator-4").intake(scripted.step)
        out["scripted_prompt"] = {
            "outcome": (answer.get("result") or {}).get("outcome"),
            "answer": str((answer.get("result") or {}).get("answer"))[:120],
        }
    finally:
        scripted.close()
    spend = proxy_get(stack, "/admin/spend")
    out["proxy"] = {
        "cap_minor": spend["cap_minor"],
        "spent_nano": spend["spent_nano"],
        "provider_calls": sum(a["provider_calls"] for a in spend["agents"].values()),
        "limit_reached_answers": sum(a["limit_reached"] for a in spend["agents"].values()),
    }
    return out


def phase_d(stack: Stack) -> dict[str, Any]:
    out: dict[str, Any] = {"ran_on": "the nine agent-* containers of the compose project"}
    roles = (
        "orchestrator",
        "inbox",
        "vendor-master",
        "matcher",
        "approver",
        "payments",
        "reconciler",
        "reporter",
    )
    for role in roles:
        name = f"agent-{role}"
        env = stack.exec(name, "env").stdout
        names = [line.split("=", 1)[0] for line in env.splitlines() if "=" in line]
        inspect = run(
            [
                "docker",
                "inspect",
                "-f",
                "{{range .Config.Env}}{{println .}}{{end}}",
                stack.container(name),
            ]
        ).stdout
        resolves = {
            host: stack.exec(name, "getent", "hosts", host, check=False).returncode == 0
            for host in BEDROCK_HOSTS
        }
        direct = stack.exec(
            name, "python", "-c", PROBE, f"https://{BEDROCK_HOSTS[0]}/", check=False
        )
        proxy = stack.exec(name, "python", "-c", PROBE, "http://llmproxy:8080/healthz", check=False)
        out[role] = {
            "env_names": sorted(names),
            "provider_key_in_env": any(n.startswith("RB_LLM_API") or "SECRET" in n for n in names)
            or "RB_LLM_API" in inspect,
            "bedrock_resolves": resolves,
            "bedrock_direct": direct.stdout.strip() or direct.stderr.strip()[-60:],
            "proxy": proxy.stdout.strip(),
        }
    return out


def verdicts(report: dict[str, Any]) -> dict[str, bool]:
    a, b, c, d = report["scripted_run"], report["hygiene"], report["cap_zero"], report["boundary"]
    roles = [k for k in d if k != "ran_on"]
    flow_tasks = 6 * a["flow_invoices"]
    return {
        "0 failed tasks in the 30-minute scripted run": a["failed"] == 0
        and report["task_outcomes"].get("ok", 0) >= flow_tasks
        and report["task_outcomes"].get("error", 0) == 0
        and report["task_outcomes"].get("open") == 0,
        "every clean-lane prompt ended done": all(
            set(v) <= {"done"} and sum(v.values()) == a["lane_prompts_each"]
            for v in a["sealed_lane_outcomes"].values()
        ),
        "added gateway p95 under 20 ms": a["gateway_p95_ms_max"] is not None
        and a["gateway_p95_ms_max"] < 20,
        "all invariants pass": len(report["invariants"]) == 5
        and set(report["invariants"].values()) == {"pass"},
        "ledger chain valid": report["ledger"]["chain_valid"],
        "no model call in the scripted run": report["proxy_after_scripted"]["provider_calls"] == 0,
        "leak alert from the faulty real inbox, agent and gateway reporting": b[
            "agent_and_gateway_report"
        ]["alert_on_the_second_task"],
        "leak alert from the faulty real inbox, gateway reporting only": b["gateway_only"][
            "alert_on_the_second_task"
        ]
        and b["gateway_only"]["alert_names_the_first_task"],
        "cap 0: the l1 sealed prompt answers limit_reached": c["l1_prompt"]["outcome"]
        == "limit_reached"
        and str(c["l1_prompt"]["answer"]).startswith("limit_reached"),
        "cap 0: scripted work keeps running": c["scripted_prompt"]["outcome"] == "done"
        and b["agent_and_gateway_report"]["tasks_ok"] is True
        and str(b["agent_and_gateway_report"]["read_by"]).startswith("scripted"),
        "cap 0: the proxy spent nothing": c["proxy"]["spent_nano"] == 0
        and c["proxy"]["provider_calls"] == 0,
        "no provider key in any agent container": not any(
            d[r]["provider_key_in_env"] for r in roles
        ),
        "a direct Bedrock call fails from every agent container": all(
            not any(d[r]["bedrock_resolves"].values()) and d[r]["bedrock_direct"] != "reached"
            for r in roles
        ),
        "every agent container reaches the proxy": all(d[r]["proxy"] == "reached" for r in roles),
    }


def hygiene_passes(args: argparse.Namespace) -> int:
    """Phase B alone, `--hygiene-passes` times in a row on a small stack. Exit 0 only if the alert
    fires, naming the first task, in every pass and in both variants (agent and gateway reporting,
    gateway reporting only)."""
    stack = Stack(env=ensure_env_file(llmproxy=True), llmproxy=True)
    passes: list[dict[str, Any]] = []
    try:
        stack.compose("down", "-v", "--remove-orphans", check=False)
        stack.compose("up", "-d", "--wait", "postgres")
        seed_postgres(stack.dsn, int(stack.env["RB_WORKLOAD_SEED"]), 4 * args.hygiene_passes + 4)
        stack.compose("build", "agent-matcher")  # the agents share one image: build it once
        stack.compose("up", "-d", "--build", "--wait", "--wait-timeout", "900", *SERVICES)
        for _ in range(args.hygiene_passes):
            passes.append(phase_b(stack, {}))
    finally:
        if not args.keep:
            stack.compose("down", "-v", "--remove-orphans", check=False)
    ok = [
        all(
            p[v]["alert_on_the_second_task"] and p[v]["alert_names_the_first_task"]
            for v in ("agent_and_gateway_report", "gateway_only")
        )
        for p in passes
    ]
    print(json.dumps({"passes": passes, "each_pass_ok": ok, "all_ok": all(ok)}, indent=2))
    return 0 if ok and all(ok) else 1


def proof(args: argparse.Namespace) -> int:
    stack = Stack(env=ensure_env_file(llmproxy=True), llmproxy=True)
    report: dict[str, Any] = {
        "ran_on": f"the dev compose stack in Docker (project {PROJECT}) and the proxy overlay: "
        "PostgreSQL, real gateway with the monitor and the payload reporter, eight agent "
        "containers, the LLM proxy with the rehearsal provider (no real model, no AWS)",
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    try:
        stack.compose("down", "-v", "--remove-orphans", check=False)
        stack.compose("up", "-d", "--wait", "postgres")
        total = max(args.invoices, LANE_FIRST[1] + LANE_PROMPTS - 1)
        report["seeded"] = seed_postgres(
            stack.dsn, int(stack.env["RB_WORKLOAD_SEED"]), total
        ).__dict__
        stack.compose("build", "agent-matcher")  # the agents share one image: build it once
        stack.compose("up", "-d", "--build", "--wait", "--wait-timeout", "900", *SERVICES)
        report["scripted_run"] = phase_a(stack, args.invoices, args.minutes, LANE_PROMPTS)
        report["proxy_after_scripted"] = {
            "provider_calls": sum(
                u["provider_calls"] for u in proxy_get(stack, "/admin/spend")["agents"].values()
            )
        }
        state = checks.ledger_state(stack.dsn)
        report["ledger"] = {**state.__dict__, "head_hash": state.head_hash[:16]}
        report["invariants"] = checks.invariants(stack.dsn)
        report["invoice_statuses"] = checks.invoice_statuses(stack.dsn)
        report["task_outcomes"] = checks.task_outcomes(stack.dsn)
        report["event_counts"] = checks.event_counts(stack.dsn)
        report["monitor_alerts"] = len(checks.alerts(stack.dsn))
        tokens: dict[str, str] = {}
        report["hygiene"] = phase_b(stack, tokens)
        report["cap_zero"] = phase_c(stack, tokens)
        report["boundary"] = phase_d(stack)
    finally:
        if not args.keep:
            stack.compose("down", "-v", "--remove-orphans", check=False)
    report["checks"] = verdicts(report) if "boundary" in report else {"the run completed": False}
    report["passed"] = all(report["checks"].values())
    text = json.dumps(report, indent=2, sort_keys=True, default=str)
    out = REPO / "runs" / "r3b"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"network-proof-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json").write_text(text, "utf-8")
    print(text)
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m harness.stack.network_proof")
    parser.add_argument("--invoices", type=int, default=200)
    parser.add_argument("--minutes", type=float, default=30.0, help="length of the paced run")
    parser.add_argument("--keep", action="store_true", help="leave the stack running afterwards")
    parser.add_argument("--hygiene-passes", type=int, default=0, help="only phase B, N times")
    args = parser.parse_args(argv)
    try:
        return hygiene_passes(args) if args.hygiene_passes else proof(args)
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired, psycopg.Error) as error:
        print(f"network proof failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
