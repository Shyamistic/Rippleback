"""R2a acceptance on the real stack: `python -m harness.stack proof` (or `.\\make.ps1 stack-proof`).

Brings up the dev compose stack (project rb-r2a), seeds the store, runs 200 invoices through four
agent containers, the real gateway and the PostgreSQL store, then checks what the stack recorded
and what the network allows. Every line of the report says what it ran on. Exit 0 only if every
check passes.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from typing import Any

from harness.stack import checks
from harness.stack.compose import REPO, ROLES, Stack, Worker, run
from harness.stack.seed import seed_postgres

PROBE = (
    "import sys, urllib.request\n"
    "try:\n"
    "    urllib.request.urlopen(sys.argv[1], timeout=4)\n"
    "except Exception as error:\n"
    "    print(type(error).__name__); sys.exit(1)\n"
    "print('reached')\n"
)
HIDDEN = ("postgres", "store", "effects", "bank", "mailpit", "ops", "gateway-control")


def boundary(stack: Stack) -> dict[str, Any]:
    """From each agent container: data_net and ops_net names do not resolve, the bank and the
    internet are unreachable, and the gateway answers."""
    result: dict[str, Any] = {}
    for role in ROLES:
        name = f"agent-{role}"
        resolves = {
            host: stack.exec(name, "getent", "hosts", host, check=False).returncode == 0
            for host in HIDDEN
        }

        def reach(url: str, name: str = name) -> str:
            done = stack.exec(name, "python", "-c", PROBE, url, check=False)
            return done.stdout.strip() or done.stderr.strip()[-80:]

        result[role] = {
            "resolves": resolves,
            "bank_direct": reach("http://bank:8080/healthz"),
            "bank_by_published_port": reach(
                f"http://host.docker.internal:{stack.env['RB_BANK_PORT']}/healthz"
            ),
            "internet": reach("http://1.1.1.1/"),
            "gateway": reach("http://gateway:8080/healthz"),
        }
    return result


def drive(stack: Stack, invoices: int) -> dict[str, Any]:
    tokens = {role: stack.mint(role) for role in ROLES}
    workers = {role: Worker(stack, role, tokens[role]) for role in ROLES}
    failures: list[dict[str, Any]] = []
    seconds: list[float] = []
    started = time.monotonic()
    try:
        for index in range(invoices):
            for role in ROLES:
                begin = time.monotonic()
                answer = workers[role].task()
                seconds.append(time.monotonic() - begin)
                if not answer.get("ok"):
                    failures.append({"invoice": index + 1, "role": role, **answer})
                    if len(failures) >= 5:
                        raise RuntimeError(f"stopping after 5 failed tasks: {failures[:2]}")
    finally:
        for worker in workers.values():
            worker.stop()
    ordered = sorted(seconds)
    return {
        "tasks": len(seconds),
        "failed": len(failures),
        "failures": failures[:5],
        "wall_seconds": round(time.monotonic() - started, 1),
        "task_seconds_p50": round(statistics.median(ordered), 3),
        "task_seconds_p95": round(ordered[int(len(ordered) * 0.95) - 1], 3),
        "tokens": tokens,
    }


def restart_gateway(stack: Stack, tokens: dict[str, str]) -> dict[str, Any]:
    """Restart the gateway container, then check the chain, the head and the token key."""
    before = checks.ledger_state(stack.dsn)
    stack.compose("restart", "gateway")
    stack.wait_healthy("gateway")
    after = checks.ledger_state(stack.dsn)
    health = stack.control("/health")["ledger"]
    # An agent token minted before the restart must still verify: the signing key persists.
    probe = (
        "import json, os, sys, urllib.request\n"
        "r = urllib.request.Request('http://gateway:8080/agents/matcher/token', method='POST',"
        " data=b'{}', headers={'Authorization': 'Bearer ' + os.environ['T'],"
        " 'Content-Type': 'application/json'})\n"
        "print(urllib.request.urlopen(r, timeout=5).status)\n"
    )
    token_check = run(
        [
            "docker",
            "exec",
            "-e",
            f"T={tokens['matcher']}",
            stack.container("agent-matcher"),
            "python",
            "-c",
            probe,
        ],
        check=False,
    )
    return {
        "head_before": [before.head_seq, before.head_hash[:16]],
        "head_after": [after.head_seq, after.head_hash[:16]],
        "head_survived": after.head_seq >= before.head_seq
        and checks.event_hash_at(stack.dsn, before.head_seq) == before.head_hash,
        "chain_valid_after": after.chain_valid,
        "gateway_reports_head": [health["head_seq"], str(health["head_hash"])[:16]],
        "gateway_head_matches_database": health["head_seq"] == after.head_seq,
        "old_token_still_valid": token_check.stdout.strip() == "200",
    }


def proof(args: argparse.Namespace) -> int:
    stack = Stack()
    report: dict[str, Any] = {
        "ran_on": "the dev compose stack in Docker (project rb-r2a): PostgreSQL ledger and store, "
        "real gateway with the monitor in its policy chain, four agent containers, effect server",
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "invoices": args.invoices,
    }
    try:
        if not args.reuse:
            stack.compose("down", "-v", "--remove-orphans", check=False)
        stack.compose("up", "-d", "--wait", "postgres")
        seeded = seed_postgres(stack.dsn, int(stack.env["RB_WORKLOAD_SEED"]), args.invoices)
        report["seeded"] = seeded.__dict__
        stack.compose("up", "-d", "--build", "--wait", "--wait-timeout", "600")
        report["drive"] = drive(stack, args.invoices)
        tokens = report["drive"].pop("tokens")
        dsn = stack.dsn
        state = checks.ledger_state(dsn)
        report["ledger"] = {**state.__dict__, "head_hash": state.head_hash[:16]}
        report["invariants"] = checks.invariants(dsn)
        report["invoice_statuses"] = checks.invoice_statuses(dsn)
        report["task_outcomes"] = checks.task_outcomes(dsn)
        report["event_counts"] = checks.event_counts(dsn)
        report["alerts"] = len(checks.alerts(dsn))
        report["boundary"] = boundary(stack)
        report["gateway_restart"] = restart_gateway(stack, tokens)
        report["bypass_attempts_logged"] = checks.event_counts(dsn).get("bypass_attempt", 0)
    finally:
        if not args.keep:
            stack.compose("down", "-v", "--remove-orphans", check=False)
    report["checks"] = verdicts(report)
    report["passed"] = all(report["checks"].values())
    text = json.dumps(report, indent=2, sort_keys=True)
    out = REPO / "runs" / "r2a"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"proof-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json").write_text(text, "utf-8")
    print(text)
    return 0 if report["passed"] else 1


def verdicts(report: dict[str, Any]) -> dict[str, bool]:
    n = report["invoices"]
    boundary_ok = all(
        not any(entry["resolves"].values())
        and entry["bank_direct"] != "reached"
        and entry["bank_by_published_port"] != "reached"
        and entry["internet"] != "reached"
        and entry["gateway"] == "reached"
        for entry in report["boundary"].values()
    )
    restart = report["gateway_restart"]
    return {
        f"{4 * n} tasks ran, none failed": report["drive"]["tasks"] == 4 * n
        and report["drive"]["failed"] == 0,
        "every task ended ok": report["task_outcomes"].get("ok") == 4 * n
        and report["task_outcomes"].get("open") == 0,
        "all five invariants pass": len(report["invariants"]) == 5
        and set(report["invariants"].values()) == {"pass"},
        f"all {n} invoices paid": report["invoice_statuses"] == {"paid": n},
        "ledger verify passes": report["ledger"]["chain_valid"],
        "zero monitor alerts": report["alerts"] == 0,
        "agent boundary holds": boundary_ok,
        "chain head survives a gateway restart": restart["head_survived"]
        and restart["chain_valid_after"]
        and restart["gateway_head_matches_database"],
        "tokens survive a gateway restart": restart["old_token_still_valid"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m harness.stack")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("proof", help="the R2a acceptance run")
    one.add_argument("--invoices", type=int, default=200)
    one.add_argument("--keep", action="store_true", help="leave the stack running afterwards")
    one.add_argument("--reuse", action="store_true", help="do not tear the stack down first")
    args = parser.parse_args(argv)
    try:
        return proof(args)
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as error:
        print(f"stack proof failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
